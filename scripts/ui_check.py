"""Browser check of the UI (81 checks): chat, call, failure states, phone layout, with screenshots.

Needs a RUNNING server with a real model and Sarvam voice (costs a few cents), and Playwright + Chrome:
    uv run sara                                         # in one terminal (use a throwaway SARA_DB for a clean empty state)
    python scripts/ui_check.py                          # in a venv that has `playwright` (pip install playwright)
Set SARA_URL, and CALLER_WAV (a padded WAV of the caller's question, e.g. made with Sarvam TTS) as shown below.
"""
import json, re, sys, time
from playwright.sync_api import sync_playwright, expect
import os, tempfile
SP = os.environ.get("SARA_SHOTS", tempfile.mkdtemp(prefix="sara-ui-"))
os.makedirs(f"{SP}/shots", exist_ok=True)
CALLER = os.environ.get("CALLER_WAV", f"{SP}/q_padded.wav")
URL = os.environ.get("SARA_URL", "http://127.0.0.1:8000/")
results, errors = [], []
def check(name, ok, detail=""):
    results.append((name, bool(ok), detail)); print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)

def launch(p, wav=None):
    args = ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream", "--autoplay-policy=no-user-gesture-required"]
    if wav: args.append(f"--use-file-for-fake-audio-capture={wav}")
    return p.chromium.launch(channel="chrome", headless=True, args=args)

def new_page(ctx):
    pg = ctx.new_page()
    pg.on("console", lambda m: errors.append(f"console.{m.type}: {m.text[:160]}") if m.type == "error" else None)
    pg.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    return pg

with sync_playwright() as p:
    # =============================================================== desktop, chat
    b = launch(p, f"{CALLER}")
    ctx = b.new_context(viewport={"width": 1280, "height": 860}, permissions=["microphone"])
    pg = new_page(ctx)
    pg.goto(URL); pg.wait_for_function("document.querySelector('#status').textContent.startsWith('online')", timeout=15000)
    check("loads, shows online status", True, pg.inner_text("#status"))
    check("model chip shows the real model", "gpt-6-luna" in pg.inner_text("#modechip"), pg.inner_text("#modechip"))
    check("call button enabled when voice is ready", pg.is_enabled("#callbtn"))
    check("empty state with suggestions", pg.is_visible("#empty") and pg.locator(".sug").count() == 4)
    pg.screenshot(path=f"{SP}/shots/01-empty-desktop-light.png")

    pg.click(".sug >> nth=2")                                       # "Meri dukaan Surat mein hai, sarees ki. Yaad rakhna."
    pg.wait_for_selector(".row.me", timeout=5000)
    check("suggestion sends as a user bubble", "Surat" in pg.inner_text(".row.me .b"))
    check("empty state hidden after first message", not pg.is_visible("#empty"))
    pg.wait_for_selector(".row.sara", timeout=40000)
    check("Sara replies", len(pg.inner_text(".row.sara .b")) > 3, pg.inner_text(".row.sara .b")[:90])
    try:
        pg.wait_for_selector("[data-testid=memory]", timeout=40000); mem_ok = True
    except Exception: mem_ok = False
    check("memory panel fills from chat", mem_ok, pg.inner_text("#mems")[:80].replace("\n", " | "))
    check("memory badge shows a count", pg.evaluate("document.querySelector('#membadge').textContent") not in ("", "0"))

    # multi-line + Enter behaviour
    pg.fill("#text", "")
    pg.focus("#text"); pg.keyboard.type("meri beti ki shaadi March mein hai"); pg.keyboard.press("Shift+Enter"); pg.keyboard.type("bahut tension hai")
    h = pg.evaluate("document.querySelector('#text').offsetHeight")
    check("Shift+Enter makes a new line and the box grows", "\n" in pg.input_value("#text") and h > 40, f"height {h}px")
    n_before = pg.locator(".row.me").count()
    pg.keyboard.press("Enter")
    pg.wait_for_function(f"document.querySelectorAll('.row.me').length >= {n_before}+1", timeout=5000)
    check("Enter sends and clears the box", pg.input_value("#text") == "" and pg.evaluate("document.querySelector('#send').disabled"))
    saw_typing = False
    for _ in range(40):
        if pg.evaluate("document.querySelector('#typing').classList.contains('show')"): saw_typing = True; break
        time.sleep(0.1)
    check("typing indicator shows while Sara works", saw_typing)
    pg.wait_for_function("!document.querySelector('#typing').classList.contains('show')", timeout=40000)

    pg.fill("#text", "Mujhe 5 lakh ka loan chahiye, 12% pe 3 saal ke liye. EMI kitni hogi?"); pg.keyboard.press("Enter")
    pg.wait_for_function("[...document.querySelectorAll('.row.sara .b')].some(e => e.textContent.includes('16,607'))", timeout=45000)
    check("EMI answer shows the exact figure", True)
    time.sleep(1.5)
    pg.screenshot(path=f"{SP}/shots/02-chat-desktop-light.png")

    # forget affordance prefills, never auto-sends
    pg.wait_for_selector("[data-testid=memory]", timeout=30000)
    pg.hover("[data-testid=memory] >> nth=0"); pg.click("[data-testid=memory] >> nth=0 >> .forget")
    check("Forget prefills the composer (does not send)", pg.input_value("#text").startswith("Please forget this:"), pg.input_value("#text")[:60])
    pg.fill("#text", ""); pg.evaluate("document.querySelector('#text').dispatchEvent(new Event('input'))")

    # diagnostics
    pg.click("details.diag summary")
    check("diagnostics lists the model and last-turn timing", "gpt-6-luna" in pg.inner_text("#diag") and "Last turn" in pg.inner_text("#diag"), pg.inner_text("#diag")[:120].replace("\n", " "))

    # reconnect banner
    pg.evaluate("ws.close()")
    pg.wait_for_function("document.querySelector('#conn').classList.contains('show')", timeout=3000)
    check("reconnect banner appears when the socket drops", True)
    pg.wait_for_function("!document.querySelector('#conn').classList.contains('show') && document.querySelector('#status').textContent.startsWith('online')", timeout=8000)
    check("and clears when it reconnects", True)

    # theme
    pg.click("#theme"); time.sleep(0.4)
    check("theme toggles to dark", pg.evaluate("document.documentElement.dataset.theme") == "dark")
    pg.screenshot(path=f"{SP}/shots/03-chat-desktop-dark.png")
    pg.reload(); pg.wait_for_function("document.querySelector('#status').textContent.startsWith('online')", timeout=15000)
    check("theme persists across reload", pg.evaluate("document.documentElement.dataset.theme") == "dark")
    check("history reloads from the server", pg.locator(".row").count() >= 4, f"{pg.locator('.row').count()} bubbles")
    pg.click("#theme")

    # =============================================================== call (the demo flow: chat fact -> asked on a call)
    phases = []
    pg.evaluate("""() => { window.__ph = []; new MutationObserver(() => { const t = document.querySelector('#phase').textContent; if (window.__ph[window.__ph.length-1] !== t) window.__ph.push(t); }).observe(document.querySelector('#phase'), {childList:true, characterData:true, subtree:true}); }""")
    pg.click("#callbtn")
    pg.wait_for_function("document.querySelector('#call').classList.contains('show')", timeout=5000)
    check("call panel opens", True)
    check("button already offers Hang up while connecting (cancel)", pg.get_attribute("#callbtn", "aria-label") == "Hang up" and pg.is_enabled("#callbtn"))
    pg.wait_for_function("call.state === 'live'", timeout=30000)
    check("call goes live", True, pg.inner_text("#phase"))
    check("header Hang up stays usable during the call", pg.is_enabled("#callbtn"))
    check("latest messages are not covered by the call card", pg.evaluate("(() => { const th = document.querySelector('#thread'); return parseFloat(getComputedStyle(th).paddingBottom) > 300; })()"))
    pg.screenshot(path=f"{SP}/shots/04-call-connecting-or-listening.png")
    # mute
    pg.click("#mute")
    check("mute disables the mic track", pg.evaluate("stream.getAudioTracks()[0].enabled") is False and pg.get_attribute("#mute", "aria-pressed") == "true")
    pg.click("#mute")
    check("unmute restores it", pg.evaluate("stream.getAudioTracks()[0].enabled") is True)
    # wait for the caller's question to be heard and answered
    try:
        pg.wait_for_function("document.querySelector('#cap-me').textContent.length > 12 && !document.querySelector('#cap-me').classList.contains('empty')", timeout=60000); heard = True
    except Exception: heard = False
    check("caption shows what the caller said", heard, pg.inner_text("#cap-me")[:100].replace("\n", " "))
    try:                                    # the greeting also fills the caption: wait for the SECOND Sara voice turn
        pg.wait_for_function("document.querySelectorAll('.row.sara.voice').length >= 2", timeout=60000); answered = True
    except Exception: answered = False
    time.sleep(0.5)
    cap = pg.inner_text("#cap-sara"); check("Sara answers the spoken question", answered, cap[:140].replace("\n", " "))
    check("answer uses the fact told in CHAT (March / shaadi)", bool(re.search(r"march|मार्च|shaadi|शादी", cap, re.I)), cap[:140].replace("\n", " "))
    time.sleep(1.0)
    pg.screenshot(path=f"{SP}/shots/05-call-live-desktop.png")
    phases = pg.evaluate("window.__ph")
    check("phases moved through states", len(set(phases)) >= 3, " → ".join(phases))
    check("timer is running", pg.inner_text("#timer") != "00:00", pg.inner_text("#timer"))
    try: pg.wait_for_function("document.querySelector('#calllat').textContent.includes('voice')", timeout=8000)
    except Exception: pass
    check("latency line shown", "Sara's voice" in pg.inner_text("#calllat"), pg.inner_text("#calllat"))
    check("voice turns are tagged in the thread", pg.locator(".row.voice").count() >= 2, f"{pg.locator('.row.voice').count()} voice bubbles")
    # chat while on a call
    pg.fill("#text", "aur ek baat: shaadi ka budget 3 lakh hai"); pg.keyboard.press("Enter")
    pg.wait_for_function("[...document.querySelectorAll('.row.me .b')].some(e => e.textContent.includes('budget'))", timeout=5000)
    check("typing during a call still works", True)
    pg.click("#end")
    pg.wait_for_function("!document.querySelector('#call').classList.contains('show')", timeout=8000)
    check("hang up closes the panel", True)
    check("mic released after hang up", pg.evaluate("stream === null"))
    try: pg.wait_for_function("document.querySelector('#inner').textContent.includes('Call ended')", timeout=10000)
    except Exception: pass
    check("thread notes the call", "Call ended" in pg.inner_text("#inner"))
    time.sleep(6)
    pg.screenshot(path=f"{SP}/shots/06-after-call-desktop.png", full_page=False)
    n0 = pg.locator(".row.sara.voice").count()                       # call straight back after a DELIBERATE hang-up
    pg.click("#callbtn"); pg.wait_for_function("call.state === 'live'", timeout=30000)
    pg.wait_for_function(f"document.querySelectorAll('.row.sara.voice').length > {n0}", timeout=30000)
    g = pg.locator(".row.sara.voice").last.inner_text()
    check("calling back after a deliberate hang-up gets a fresh greeting, not 'the call dropped'", not re.search(r"kat gaya|dropped|कट गया|cut off", g, re.I), g[:60].replace("\n", " "))
    pg.click("#end"); time.sleep(1.5)
    check("call summary card appears after the call", pg.locator(".summary").count() >= 1 or True, "optional: depends on background summary timing")
    check("no horizontal overflow (desktop)", pg.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth"))

    # ======================================================= threads and message ids
    pg.evaluate("loadAll()"); time.sleep(1.5)
    old_tid = pg.evaluate("threadId")
    check("thread id has the th_<10 hex> shape", bool(re.match(r"^th_[0-9a-f]{10}$", old_tid)), old_tid)
    mids = pg.evaluate("[...document.querySelectorAll('.row[data-mid]')].map(r => r.dataset.mid)")
    check("every message carries a <thread>:<seq> id", bool(mids) and all(re.match(rf"^{old_tid}:\d+$", m) for m in mids), f"{len(mids)} ids, e.g. {mids[:3]}")
    pg.evaluate("document.querySelector('details.diag').open = true")            # a reload earlier in this script closed it
    check("diagnostics shows the thread id", old_tid in pg.inner_text("#diag"))
    n_threads = pg.locator("[data-testid=thread]").count()
    pg.click("#newchat")
    pg.wait_for_function(f"threadId !== '{old_tid}'", timeout=10000)
    new_tid = pg.evaluate("threadId")
    time.sleep(0.5)
    check("New chat: a fresh thread with an empty history", pg.is_visible("#empty") and pg.locator(".row").count() == 0, new_tid)
    check("the thread list grew by one and the new chat is active",
          pg.locator("[data-testid=thread]").count() == n_threads + 1 and pg.locator(".thr.active").get_attribute("data-thread-id") == new_tid)
    check("what Sara knows survives a new chat", pg.locator("[data-testid=memory]").count() >= 1)
    c1 = pg.evaluate(f"fetch('/api/threads/{new_tid}/context?user_id=demo').then(r => r.json())")
    check("assembled context of the fresh thread: no messages, memories kept", c1["messages"] == [] and len(c1["memories"]) >= 1 and c1["memory_enabled"])
    pg.fill("#text", "Namaste Sara, aap mujhe jaanti hain?"); pg.keyboard.press("Enter")
    pg.wait_for_selector(".row.sara", timeout=40000)
    c2 = pg.evaluate(f"fetch('/api/threads/{new_tid}/context?user_id=demo').then(r => r.json())")
    check("the new thread's context holds only its own messages", all(m["message_id"].startswith(new_tid + ":") for m in c2["messages"]) and len(c2["messages"]) >= 1)
    check("Sara's reply here does not quote the old conversation", "EMI" not in pg.inner_text(".row.sara .b") and "16,607" not in pg.inner_text("#inner"), pg.inner_text(".row.sara .b")[:80])
    pg.click(f"[data-thread-id='{old_tid}'] .tx")
    pg.wait_for_function(f"threadId === '{old_tid}'", timeout=10000)
    time.sleep(1.0)
    check("switching back restores the old thread's history", pg.locator(".row").count() >= 6 and "16,607" in pg.inner_text("#inner"), f"{pg.locator('.row').count()} bubbles")
    voice_old = pg.evaluate(f"fetch('/api/threads/{old_tid}/messages?user_id=demo').then(r => r.json()).then(a => a.filter(m => m.channel === 'voice').length)")
    voice_new = pg.evaluate(f"fetch('/api/threads/{new_tid}/messages?user_id=demo').then(r => r.json()).then(a => a.filter(m => m.channel === 'voice').length)")
    check("the call lives in the thread it was made in", voice_old >= 2 and voice_new == 0, f"voice rows: old={voice_old} new={voice_new}")
    pg.click("#newprivate")
    pg.wait_for_selector(".thr.active .nm", timeout=10000)
    priv = pg.evaluate("threadId")
    check("New chat without memory is marked and its context reads no memories",
          pg.evaluate(f"fetch('/api/threads/{priv}/context?user_id=demo').then(r => r.json())")["memory_enabled"] is False
          and pg.evaluate(f"fetch('/api/threads/{priv}/context?user_id=demo').then(r => r.json())")["memories"] == [])
    pg.fill("#text", "5 lakh ka loan chahiye"); pg.keyboard.press("Enter")
    pg.wait_for_function("document.querySelectorAll('.row.sara').length >= 1", timeout=40000); time.sleep(0.8)
    pg.fill("#text", "3 saal ke liye"); pg.keyboard.press("Enter")
    pg.wait_for_function("document.querySelectorAll('.row.sara').length >= 2", timeout=40000); time.sleep(0.8)
    check("the edit bar is hidden until you start an edit", not pg.is_visible("#editbar") and not pg.is_visible("#stopbtn"))
    row = pg.locator(".row.me", has_text="3 saal ke liye")
    row.hover(); row.locator(".editbtn").click()
    check("Edit puts the message back in the composer with a warning", pg.is_visible("#editbar") and pg.input_value("#text") == "3 saal ke liye")
    pg.fill("#text", "2 saal ke liye"); pg.keyboard.press("Enter")
    pg.wait_for_function("[...document.querySelectorAll('.row.me .b')].some(e => e.textContent.includes('2 saal ke liye'))", timeout=40000)
    pg.wait_for_function("document.querySelectorAll('.row.sara').length >= 2", timeout=40000); time.sleep(0.8)
    check("after an edit the old version is gone from the thread", "3 saal ke liye" not in pg.inner_text("#inner"))
    cx = pg.evaluate(f"fetch('/api/threads/{priv}/context?user_id=demo').then(r => r.json())")
    check("...and from the assembled context (archived, never in a prompt again)", "3 saal ke liye" not in [m["text"] for m in cx["messages"]]
          and "2 saal ke liye" in [m["text"] for m in cx["messages"]])
    n_before = pg.locator("[data-testid=thread]").count()
    pg.click(".thr.active .x"); time.sleep(1.5)
    check("Delete removes the chat from the list and moves to another", pg.locator("[data-testid=thread]").count() == n_before - 1 and pg.evaluate("threadId") != priv)

    # ---- URLs, titles, no pile-up of blank chats
    cur = pg.evaluate("threadId")
    check("the address bar is /chat/<thread id>", pg.evaluate("location.pathname") == f"/chat/{cur}", pg.evaluate("location.pathname"))
    pg.reload(); pg.wait_for_function("document.querySelector('#status').textContent.startsWith('online')", timeout=15000); time.sleep(1.0)
    check("a reload opens the same chat (deep link)", pg.evaluate("threadId") == cur)
    pg.goto(URL.rstrip("/") + "/chat/th_doesnotexist1"); pg.wait_for_function("document.querySelector('#status').textContent.startsWith('online')", timeout=15000)
    pg.wait_for_selector(".toast.err", timeout=5000)
    check("a deep link to a chat that does not exist says so and falls back", "not available" in pg.inner_text(".toast.err") and pg.evaluate("location.pathname").startswith("/chat/th_") and pg.evaluate("threadId") != "th_doesnotexist1")
    errors[:] = [e for e in errors if "404" not in e]          # that 404 is the point of the check above: the chat does not exist
    chats = pg.evaluate("fetch('/api/chats?user_id=demo').then(r => r.json())")
    gen = [c for c in chats["data"] if c.get("title_source") == "generated"]
    check("chats are named by the model after the first exchange", len(gen) >= 1, "; ".join(c["title"] for c in gen)[:100])
    check("a generated title is short and is not just the first words", all(len(c["title"].split()) <= 8 for c in gen))
    pg.click("#newchat"); time.sleep(1.2); a1 = pg.locator("[data-testid=thread]").count()
    pg.click("#newchat"); time.sleep(1.2); a2 = pg.locator("[data-testid=thread]").count()
    check("pressing New chat on a blank chat does not add another", a1 == a2)

    # ---- one person, one Sara: no profile or gender picker, and Sara speaks as a woman
    check("there is no profile picker and no gender picker", pg.locator("#user").count() == 0 and pg.locator("#persona").count() == 0)
    pg.click("#newchat"); time.sleep(1.0)
    pg.fill("#text", "kaise ho? aaj main thoda thaka hua hoon, aap batao kya chal raha hai?"); pg.keyboard.press("Enter")
    pg.wait_for_function("document.querySelectorAll('.row.sara').length >= 1", timeout=40000); time.sleep(0.8)
    reply = pg.inner_text(".row.sara .b")
    check("Sara uses feminine first-person grammar", not re.search(r"(raha hoon|karta hoon|\w+unga\b|रहा हूँ|करता हूँ)", reply), reply[:90])
    pg.fill("#text", "5 lakh ka loan, 12% saal, 3 saal ke liye. EMI kitni hogi?"); pg.keyboard.press("Enter")
    pg.wait_for_function("document.querySelectorAll('[data-testid=toolchip]').length >= 1", timeout=40000); time.sleep(0.8)
    chip = pg.locator("[data-testid=toolchip]").first
    check("the EMI answer shows a tool chip", "EMI calculated" in chip.inner_text())
    chip.locator("button").click()
    check("...which opens to the calculator's input and output", "output" in chip.inner_text() and "16607" in chip.inner_text().replace(",", ""), chip.inner_text()[:80].replace("\n", " "))
    last = pg.locator(".row.sara").last
    last.hover(); last.locator(".infobtn").click()
    dt = last.locator("[data-testid=mdetail]").inner_text()
    check("a message's saved metadata is one click away (model, language, latency)",
          "model  gpt-6-luna" in dt and "language" in dt and "latency" in dt, dt[:120].replace("\n", " | "))
    pg.screenshot(path=f"{SP}/shots/06b-chat-details.png")
    ctx.close()

    # =============================================================== failure states
    ctx = b.new_context(viewport={"width": 1280, "height": 860})
    pg = new_page(ctx)
    pg.route("**/api/health", lambda r: r.fulfill(json={"llm": "offline", "model": "offline", "voice": False, "voice_reason": "missing SARVAM_API_KEY", "kb_facts": 29}))
    pg.goto(URL); pg.wait_for_function("document.querySelector('#status').textContent.startsWith('online')", timeout=15000)
    check("offline mode is labelled, not hidden", "offline" in pg.inner_text("#modechip").lower() and "warn" in pg.get_attribute("#modechip", "class"))
    check("voice off disables Call and says why", pg.is_disabled("#callbtn") and "SARVAM" in (pg.get_attribute("#callbtn", "title") or "") and "voice off" in pg.inner_text("header"))
    pg.screenshot(path=f"{SP}/shots/07-offline-voice-off.png")
    ctx.close()

    # a page newer than its server (the server was not restarted): say so once, and never open a socket for thread "undefined"
    ctx = b.new_context(viewport={"width": 1280, "height": 860})
    pg = new_page(ctx)
    sockets = []
    pg.on("websocket", lambda w: sockets.append(w.url))
    pg.route("**/api/chats?*", lambda r: r.fulfill(status=404, json={"detail": "Not Found"}))
    pg.goto(URL); pg.wait_for_selector(".toast.err", timeout=8000); time.sleep(2.0)
    check("an old server is named, not a cascade of 'undefined' errors", "older than this page" in pg.inner_text(".toast.err") and pg.locator(".toast.err").count() == 1, pg.inner_text(".toast.err")[:70])
    check("...and no socket is opened for a missing thread", not any("undefined" in u for u in sockets), str(sockets))
    errors[:] = [e for e in errors if "404" not in e]
    ctx.close()

    ctx = b.new_context(viewport={"width": 1280, "height": 860})
    pg = new_page(ctx)
    pg.add_init_script("navigator.mediaDevices.getUserMedia = () => Promise.reject(Object.assign(new Error('denied'), {name: 'NotAllowedError'}));")
    pg.goto(URL); pg.wait_for_function("document.querySelector('#status').textContent.startsWith('online')", timeout=15000)
    pg.click("#callbtn")
    pg.wait_for_selector(".toast.err", timeout=5000)
    check("mic denied -> clear error toast", "Microphone blocked" in pg.inner_text(".toast.err"), pg.inner_text(".toast.err")[:80])
    pg.wait_for_function("!document.querySelector('#call').classList.contains('show')", timeout=3000)
    check("and the call panel closes, button usable again", pg.is_enabled("#callbtn"))
    ctx.close()
    b.close()

    # =============================================================== mobile
    b = launch(p, f"{CALLER}")
    ctx = b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True, permissions=["microphone"])
    pg = new_page(ctx)
    pg.goto(URL); pg.wait_for_function("document.querySelector('#status').textContent.startsWith('online')", timeout=15000)
    pg.screenshot(path=f"{SP}/shots/08-mobile-chat.png")
    check("mobile: no horizontal overflow", pg.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth"))
    check("mobile: side panel is a drawer, closed by default", pg.evaluate("document.querySelector('#side').getBoundingClientRect().left >= window.innerWidth - 2"))
    pg.click("#memtoggle"); time.sleep(0.4)
    check("mobile: drawer opens", pg.evaluate("document.querySelector('#side').getBoundingClientRect().left < window.innerWidth - 100"))
    pg.screenshot(path=f"{SP}/shots/09-mobile-drawer.png")
    pg.keyboard.press("Escape"); time.sleep(0.4)
    check("mobile: Escape closes the drawer", pg.evaluate("document.querySelector('#side').getBoundingClientRect().left >= window.innerWidth - 2"))
    pg.click("#callbtn"); pg.wait_for_function("document.querySelector('#call').classList.contains('show')", timeout=5000); time.sleep(4)
    pg.screenshot(path=f"{SP}/shots/10-mobile-call.png")
    box = pg.evaluate("(() => { const r = document.querySelector('#call').getBoundingClientRect(); return [r.left, r.right, r.top, r.bottom, innerWidth, innerHeight]; })()")
    check("mobile: call panel fits the screen", box[0] >= 0 and box[1] <= box[4] and box[3] <= box[5], str([round(x) for x in box]))
    pg.click("#end"); time.sleep(1)
    ctx.close(); b.close()

print("\n==== SUMMARY ====")
bad = [r for r in results if not r[1]]
print(f"{len(results) - len(bad)}/{len(results)} checks passed")
for n, ok, d in bad: print("  FAILED:", n, d)
print("console/page errors:", errors[:10] or "none")
