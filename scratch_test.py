import asyncio
from playwright.async_api import async_playwright

async def main():
    async with async_playwright() as p:
        # Launch browser headlessly to dump HTML
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()
        print("Navigating to Indeed...")
        await page.goto("https://in.indeed.com/jobs?q=Android+Developer&l=Noida")
        await page.wait_for_timeout(3000)
        
        cards = await page.query_selector_all('[data-testid="slider_item"]')
        print(f"Found {len(cards)} cards.")
        
        if cards:
            card = cards[0]
            html = await card.inner_html()
            print("--- HTML of first card ---")
            print(html[:2000])
            print("--------------------------")
        else:
            print("No cards found.")
            
        await browser.close()

if __name__ == "__main__":
    asyncio.run(main())
