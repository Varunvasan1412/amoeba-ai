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
async def run(pw, question, pick):
    b = await pw.chromium.launch(); p = await b.new_page(viewport={"width": 480, "height": 950})
    frames = []
    p.on("websocket", lambda ws: ws.on("framereceived", lambda d: frames.append(d)) if "/api/ws/chat" in ws.url else None)
    await p.goto(f"http://localhost:5173/widget?mode=widget&api_key={KEY}"); await p.wait_for_timeout(2500)
    if not await p.locator("button:has-text('Operations')").count():
        await p.locator("button").last.click(); await p.wait_for_timeout(1200)
    await p.locator("button:has-text('Operations')").first.click()
    box = p.locator("textarea").last; await box.fill(question); await box.press("Enter"); await wait(p)
    replies = [json.loads(d) for d in frames if '"chat_response"' in d]
    choices = [a for a in replies[-1].get("actions", []) if a["type"] == "record_type_choices"]
    print(f"\n{question!r}\n  -> {replies[-1]['text'][:80]!r}\n  buttons: {[o['label'] for o in choices[0]['payload']['options']] if choices else None}")
    await p.locator(f"button:has-text('{pick}')").last.click(); await wait(p)
    replies = [json.loads(d) for d in frames if '"chat_response"' in d]
    card = [a for a in replies[-1].get("actions", []) if a["type"] in ("confirmation", "crud_confirmation")]
    print(f"  clicked {pick!r} -> {replies[-1]['text'][:90]!r}\n  card: {card[0]['payload'].get('fields') if card else None}")
    await p.screenshot(path=f"{OUT}/typepick_{pick.split()[0].lower()}.png")
    if await p.get_by_role("button", name="Cancel", exact=True).count():
        await p.get_by_role("button", name="Cancel", exact=True).last.click(); await wait(p)
        print("  cancelled:", [json.loads(d)["text"] for d in frames if '"chat_response"' in d][-1][:40])
    await b.close()
async def main():
    async with async_playwright() as pw:
        await run(pw, "change Dharshini's mobile number to 9000011111", "Customers")
        await run(pw, "change Mohanapriya's city to Erode", "Employee Master")
asyncio.run(main())
