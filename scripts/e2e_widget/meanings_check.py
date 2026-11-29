import asyncio, re, sys, json
from playwright.async_api import async_playwright
OUT = sys.argv[1]
f = open(r"D:/Xaamp-8.2/htdocs/new-look/app/Views/template/footer.php", encoding="utf-8", errors="ignore").read()
KEY = dict((s, k) for s, k in re.findall(r'src="([^"]*widget-loader\.js)"\s*data-api-key="([^"]+)"', f))["http://localhost:5173/widget-loader.js"]
async def wait(p):
    await p.wait_for_timeout(1500)
    for _ in range(300):
        if not await p.locator(".animate-bounce").count(): break
        await p.wait_for_timeout(500)
    await p.wait_for_timeout(700)
async def last_answer(p):
    t = await p.locator("body").inner_text()
    m = re.findall(r"(?:Pending|Invoice)[^\n]*?\*?\*?[:]\s*\**(\d+)\**", t)
    return re.findall(r"\b(\d+)\b", (await p.locator("div.prose, [class*='rounded-2xl']").last.inner_text()))[:3]
async def session(pw):
    b = await pw.chromium.launch(); p = await b.new_page(viewport={"width": 480, "height": 950})
    frames = []
    p.on("websocket", lambda ws: ws.on("framereceived", lambda d: frames.append(d)) if "/api/ws/chat" in ws.url else None)
    await p.goto(f"http://localhost:5173/widget?mode=widget&api_key={KEY}"); await p.wait_for_timeout(2500)
    if not await p.locator("button:has-text('Operations')").count():
        await p.locator("button").last.click(); await p.wait_for_timeout(1200)
    await p.locator("button:has-text('Operations')").first.click()
    return b, p, frames
def answers(frames):
    out = []
    for d in frames:
        try: m = json.loads(d)
        except Exception: continue
        if m.get("type") == "chat_response": out.append(m)
    return out
def summary(m):
    ch = [a for a in m.get("actions", []) if a["type"] == "meaning_choices"]
    return m["text"][:70].replace("\n", " "), ([o["label"] for o in ch[0]["payload"]["options"]] if ch else [])
async def main():
    async with async_playwright() as pw:
        for round_no in range(1, 5):
            b, p, frames = await session(pw)
            box = p.locator("textarea").last; await box.fill("how many pending invoices?"); await box.press("Enter"); await wait(p)
            text, opts = summary(answers(frames)[-1])
            print(f"round {round_no}: ask   -> {text!r}  did-you-mean={opts}")
            if round_no <= 3 and opts:
                await p.locator("button:has-text('Invoice Ageing')").last.click(); await wait(p)
                text2, opts2 = summary(answers(frames)[-1])
                print(f"          click -> {text2!r}  did-you-mean={opts2}")
            if round_no == 1:
                await p.screenshot(path=f"{OUT}/meanings_widget.png")
            await b.close()
        b, p, frames = await session(pw)
        box = p.locator("textarea").last; await box.fill("how many quotations do we have?"); await box.press("Enter"); await wait(p)
        print("normal question:", summary(answers(frames)[-1]))
        await b.close()
asyncio.run(main())
