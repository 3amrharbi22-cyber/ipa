import os, zipfile, plistlib, asyncio, io, threading, time
from pathlib import Path
from http.server import BaseHTTPRequestHandler, HTTPServer
from telethon import TelegramClient, events
from PIL import Image

API_ID=int(os.environ["API_ID"]); API_HASH=os.environ["API_HASH"]
from telethon.sessions import StringSession
client=TelegramClient(StringSession(os.environ["SESSION_STRING"]), API_ID, API_HASH)
sessions={}
chat_msgs={}
def track(e,msg=None):
    chat_msgs.setdefault(e.chat_id,[]).append(e.id)
    if msg: chat_msgs[e.chat_id].append(msg.id)

class H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"IPA Editor Bot OK")
    def log_message(self,*a): pass
threading.Thread(target=lambda: HTTPServer(("0.0.0.0",7860),H).serve_forever(),daemon=True).start()

def edit_ipa(src,dst,new_name=None,new_bundle=None,icon_bytes=None):
    # Streaming zip edit: no full extract, handles multi-GB IPAs
    with zipfile.ZipFile(src) as zin:
        names=zin.namelist()
        plist_name=next((n for n in names if n.startswith("Payload/") and n.endswith(".app/Info.plist") and n.count("/")==2),None)
        if not plist_name: raise ValueError("ما لقيت Info.plist داخل الملف")
        app_dir=plist_name.rsplit("/",1)[0]+"/"
        pl=plistlib.loads(zin.read(plist_name))
        if new_name: pl["CFBundleDisplayName"]=new_name; pl["CFBundleName"]=new_name
        if new_bundle: pl["CFBundleIdentifier"]=new_bundle
        icon_files={}
        if icon_bytes:
            img=Image.open(io.BytesIO(icon_bytes)).convert("RGB")
            try: icons=pl["CFBundleIcons"]["CFBundlePrimaryIcon"]["CFBundleIconFiles"]
            except Exception: icons=["AppIcon60x60"]
            for name in icons:
                for scale,suffix in [(2,"@2x"),(3,"@3x")]:
                    base=60 if "60" in name else 76 if "76" in name else 83.5 if "83" in name else 60
                    size=int(base*scale); buf=io.BytesIO()
                    img.resize((size,size)).save(buf,"PNG")
                    icon_files[app_dir+f"{name}{suffix}.png"]=buf.getvalue()
            buf=io.BytesIO(); img.resize((1024,1024)).save(buf,"PNG")
            icon_files[app_dir+"iTunesArtwork@2x.png"]=buf.getvalue()
        new_plist=plistlib.dumps(pl)
        written=set()
        with zipfile.ZipFile(dst,"w",zipfile.ZIP_DEFLATED,compresslevel=1) as zout:
            for item in zin.infolist():
                if item.filename==plist_name:
                    zout.writestr(item,new_plist)
                elif item.filename in icon_files:
                    zout.writestr(item,icon_files[item.filename]); written.add(item.filename)
                elif item.is_dir():
                    zout.writestr(item,b"")
                else:
                    # copy entry streamed, keep stored entries stored
                    info=zipfile.ZipInfo(item.filename,item.date_time)
                    info.compress_type=item.compress_type
                    info.external_attr=item.external_attr
                    with zin.open(item) as fin, zout.open(info,"w",force_zip64=True) as fout:
                        while True:
                            chunk=fin.read(1024*1024)
                            if not chunk: break
                            fout.write(chunk)
            for name,data in icon_files.items():
                if name not in written: zout.writestr(name,data)

@client.on(events.NewMessage(func=lambda e: e.is_private and not e.out and (e.raw_text or "").strip() in ("/start","تعديل","تعديل ipa","IPA")))
async def start(e):
    track(e)
    await e.respond("📱 تعديل IPA\nارسل ملف .ipa وأعدّل لك اسمه والبندل والصورة.\nبعد التعديل يحتاج توقيع من جديد (ESign).\nاكتب . لمسح المحادثة.")

@client.on(events.NewMessage(func=lambda e: e.is_private and not e.out and e.document and (e.file.name or "").lower().endswith(".ipa")))
async def got_ipa(e):
    track(e); msg=await e.respond("⏳ أنزّل الملف...")
    last=[0.0]
    async def progress(done,total):
        now=time.time()
        if total and now-last[0]>=5:
            last[0]=now
            try: await msg.edit(f"⏳ أنزّل الملف... {done*100//total}% ({done//1048576}/{total//1048576} MB)")
            except Exception: pass
    print(f"DOWNLOAD start {e.file.name} {e.file.size}",flush=True)
    path=await e.download_media(file="downloads/",progress_callback=progress)
    print(f"DOWNLOAD done {path}",flush=True)
    sessions[e.sender_id]={"ipa":path,"name":None,"bundle":None,"icon":None,"step":"name"}
    await msg.edit("✏️ ارسل الاسم الجديد للتطبيق، أو ارسل «تخطي»")

@client.on(events.NewMessage(func=lambda e: e.is_private and not e.out and e.photo and sessions.get(e.sender_id,{}).get("step")=="icon"))
async def got_icon(e):
    track(e); s=sessions[e.sender_id]; s["icon"]=await e.download_media(bytes)
    await process(e,s)

@client.on(events.NewMessage(pattern=r"^\.$"))
async def delete_chat(e):
    ids=chat_msgs.pop(e.chat_id,[])+[e.id]
    sessions.pop(e.sender_id,None)
    try: await client.delete_messages(e.chat_id,ids)
    except Exception: pass
    m=await e.respond("🗑️ انمسحت المحادثة. ارسل /start لبداية جديدة")
    chat_msgs[e.chat_id]=[m.id]

@client.on(events.NewMessage(func=lambda e: e.is_private and not e.out and e.text and not e.text.startswith("/") and e.sender_id in sessions))
async def got_text(e):
    track(e); s=sessions[e.sender_id]; t=e.text.strip()
    if s["step"]=="name":
        s["name"]=None if t=="تخطي" else t; s["step"]="bundle"
        await e.respond("🆔 ارسل البندل الجديد مثال com.example.app أو «تخطي»")
    elif s["step"]=="bundle":
        s["bundle"]=None if t=="تخطي" else t; s["step"]="icon"
        await e.respond("🖼️ ارسل صورة الأيقونة الجديدة، أو ارسل «تخطي»")
    elif s["step"]=="icon" and t=="تخطي":
        await process(e,s)

async def process(e,s):
    msg=await e.respond("⚙️ أعدّل الملف...")
    out=f"downloads/{s['name'] or Path(s['ipa']).stem}_edited.ipa"
    try:
        await asyncio.to_thread(edit_ipa,s["ipa"],out,s["name"],s["bundle"],s["icon"])
        last=[0.0]
        async def up_progress(done,total):
            now=time.time()
            if total and now-last[0]>=5:
                last[0]=now
                try: await msg.edit(f"📤 أرفع الملف المعدّل... {done*100//total}% ({done//1048576}/{total//1048576} MB)")
                except Exception: pass
        print(f"UPLOAD start {out} {os.path.getsize(out)}",flush=True)
        sent=await client.send_file(e.chat_id,out,caption="✅ تم التعديل — وقّعه من جديد في ESign\nارسل . لمسح المحادثة وبدء محادثة جديدة",progress_callback=up_progress)
        print("UPLOAD done",flush=True)
        track(e,sent)
        await msg.delete()
    except Exception as ex:
        await msg.edit(f"❌ خطأ: {ex}")
    finally:
        for p in [s.get("ipa"),out]:
            try: os.remove(p)
            except Exception: pass
        sessions.pop(e.sender_id,None)

async def main():
    Path("downloads").mkdir(exist_ok=True)
    await client.start()
    print("READY ipa-editor",flush=True)
    await client.run_until_disconnected()
asyncio.run(main())
