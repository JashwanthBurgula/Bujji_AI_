"""
Browser automation tool for web interaction.
"""
import asyncio
from typing import Dict, Any, Optional
from loguru import logger
from bs4 import BeautifulSoup
import httpx

try:
    from playwright.async_api import async_playwright, Page, Browser
except ImportError:
    async_playwright = None

class BrowserTool:
    """Tool for automating browser tasks and searching the web."""
    
    def __init__(self):
        self.playwright = None
        self.browser = None
        self.context = None
        self.page = None
        
    async def _ensure_browser(self):
        """Ensure Playwright browser is running."""
        if async_playwright is None:
            raise ImportError("playwright is not installed. Run 'pip install playwright' and 'playwright install'")
            
        if not self.browser:
            self.playwright = await async_playwright().start()
            self.browser = await self.playwright.chromium.launch(headless=False)
            self.context = await self.browser.new_context()
            self.page = await self.context.new_page()

    async def _async_search_google(self, query: str) -> Dict[str, Any]:
        """Search Google and return top results."""
        try:
            # Fallback to simple HTTP if no Playwright
            if async_playwright is None:
                return self._fallback_search(query)
                
            await self._ensure_browser()
            await self.page.goto(f"https://www.google.com/search?q={query}")
            await self.page.wait_for_selector("div.g")
            
            # Extract results
            results = await self.page.evaluate('''() => {
                const elements = document.querySelectorAll('div.g');
                return Array.from(elements).slice(0, 5).map(el => {
                    const titleEl = el.querySelector('h3');
                    const linkEl = el.querySelector('a');
                    const descEl = el.querySelector('.VwiC3b');
                    return {
                        title: titleEl ? titleEl.innerText : '',
                        url: linkEl ? linkEl.href : '',
                        description: descEl ? descEl.innerText : ''
                    };
                }).filter(r => r.title && r.url);
            }''')
            
            return {"success": True, "result": results, "message": f"Found {len(results)} results for '{query}'"}
        except Exception as e:
            logger.error(f"Error searching Google: {e}")
            return self._fallback_search(query)
            
    def _fallback_search(self, query: str) -> Dict[str, Any]:
        """Fallback search using httpx and beautifulsoup."""
        try:
            headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
            response = httpx.get(f"https://html.duckduckgo.com/html/?q={query}", headers=headers)
            soup = BeautifulSoup(response.text, "html.parser")
            
            results = []
            for a in soup.find_all('a', class_='result__snippet', limit=5):
                results.append({
                    "title": a.get('title', 'Result'),
                    "url": a.get('href', ''),
                    "description": a.text
                })
                
            return {"success": True, "result": results, "message": f"Found {len(results)} fallback results"}
        except Exception as e:
            return {"success": False, "result": None, "message": f"Search failed: {e}"}

    async def _async_open_url(self, url: str) -> Dict[str, Any]:
        """Open a URL in the browser."""
        try:
            await self._ensure_browser()
            if not url.startswith('http'):
                url = 'https://' + url
            await self.page.goto(url)
            title = await self.page.title()
            return {"success": True, "result": title, "message": f"Opened {url}"}
        except Exception as e:
            logger.error(f"Error opening URL {url}: {e}")
            return {"success": False, "result": None, "message": str(e)}

    async def _async_get_page_content(self, url: str) -> Dict[str, Any]:
        """Fetch text content from a URL."""
        try:
            if async_playwright is None:
                response = httpx.get(url if url.startswith('http') else 'https://'+url)
                soup = BeautifulSoup(response.text, "html.parser")
                text = soup.get_text(separator='\n', strip=True)
                return {"success": True, "result": text[:5000], "message": "Fetched page content via HTTP"}
                
            await self._ensure_browser()
            if not url.startswith('http'):
                url = 'https://' + url
            await self.page.goto(url)
            
            # Extract main text
            text = await self.page.evaluate('''() => {
                return document.body.innerText;
            }''')
            
            return {"success": True, "result": text[:5000], "message": f"Fetched content from {url}"}
        except Exception as e:
            logger.error(f"Error getting page content: {e}")
            return {"success": False, "result": None, "message": str(e)}

    async def _async_search_and_summarize(self, query: str) -> Dict[str, Any]:
        """Search and summarize top results."""
        search_res = await self._async_search_google(query)
        if not search_res["success"]:
            return search_res
            
        results = search_res["result"]
        summary = f"Summary for '{query}':\n\n"
        for i, res in enumerate(results, 1):
            summary += f"{i}. {res['title']}\n{res['description']}\nSource: {res['url']}\n\n"
            
        return {"success": True, "result": summary, "message": f"Summarized {len(results)} results"}

    async def _async_fill_form(self, url: str, fields: Dict[str, str]) -> Dict[str, Any]:
        """Fill a web form."""
        try:
            await self._ensure_browser()
            await self.page.goto(url)
            
            for selector, value in fields.items():
                await self.page.fill(selector, value)
                
            return {"success": True, "result": True, "message": f"Filled {len(fields)} fields"}
        except Exception as e:
            logger.error(f"Error filling form: {e}")
            return {"success": False, "result": None, "message": str(e)}

    async def _async_download_file(self, url: str, save_path: Optional[str] = None) -> Dict[str, Any]:
        """Download a file."""
        try:
            if not save_path:
                save_path = url.split('/')[-1]
                
            async with httpx.AsyncClient() as client:
                response = await client.get(url)
                response.raise_for_status()
                with open(save_path, 'wb') as f:
                    f.write(response.content)
                    
            return {"success": True, "result": save_path, "message": f"Downloaded to {save_path}"}
        except Exception as e:
            logger.error(f"Error downloading file: {e}")
            return {"success": False, "result": None, "message": str(e)}

    async def _async_take_screenshot(self, url: Optional[str] = None) -> Dict[str, Any]:
        """Take a screenshot of a webpage."""
        try:
            await self._ensure_browser()
            if url:
                await self.page.goto(url)
                
            path = "browser_screenshot.png"
            await self.page.screenshot(path=path)
            return {"success": True, "result": path, "message": f"Screenshot saved to {path}"}
        except Exception as e:
            logger.error(f"Error taking screenshot: {e}")
            return {"success": False, "result": None, "message": str(e)}

    async def _async_get_current_url(self) -> Dict[str, Any]:
        """Get current URL."""
        try:
            if not self.page:
                return {"success": False, "result": None, "message": "Browser not running"}
                
            url = self.page.url
            return {"success": True, "result": url, "message": f"Current URL: {url}"}
        except Exception as e:
            return {"success": False, "result": None, "message": str(e)}

    async def _async_close(self) -> None:
        """Close browser resources."""
        if self.browser:
            await self.browser.close()
        if self.playwright:
            await self.playwright.stop()
            
        self.browser = None
        self.context = None
        self.page = None
        self.playwright = None

    def search_google(self, query: str) -> Dict[str, Any]:
        return asyncio.run(self._async_search_google(query))

    def open_url(self, url: str) -> Dict[str, Any]:
        return asyncio.run(self._async_open_url(url))

    def get_page_content(self, url: str) -> Dict[str, Any]:
        return asyncio.run(self._async_get_page_content(url))

    def search_and_summarize(self, query: str) -> Dict[str, Any]:
        return asyncio.run(self._async_search_and_summarize(query))

    def fill_form(self, url: str, fields: Dict[str, str]) -> Dict[str, Any]:
        return asyncio.run(self._async_fill_form(url, fields))

    def download_file(self, url: str, save_path: Optional[str] = None) -> Dict[str, Any]:
        return asyncio.run(self._async_download_file(url, save_path))

    def take_screenshot(self, url: Optional[str] = None) -> Dict[str, Any]:
        return asyncio.run(self._async_take_screenshot(url))

    def get_current_url(self) -> Dict[str, Any]:
        return asyncio.run(self._async_get_current_url())

    def close(self) -> None:
        asyncio.run(self._async_close())

    def execute(self, action: str, **kwargs) -> Dict[str, Any]:
        """Execute a browser action."""
        actions = {
            "search_google": self.search_google,
            "open_url": self.open_url,
            "get_page_content": self.get_page_content,
            "search_and_summarize": self.search_and_summarize,
            "fill_form": self.fill_form,
            "download_file": self.download_file,
            "take_screenshot": self.take_screenshot,
            "get_current_url": self.get_current_url,
            "close": lambda: {"success": True, "result": self.close(), "message": "Browser closed"}
        }
        
        if action in actions:
            try:
                return actions[action](**kwargs)
            except TypeError as e:
                return {"success": False, "result": None, "message": f"Invalid arguments for {action}: {e}"}
        
        return {"success": False, "result": None, "message": f"Unknown action: {action}"}
