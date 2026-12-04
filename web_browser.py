"""Headless-браузер и HTTP-инструменты для автономного поиска."""
import logging, requests
from typing import Any

log = logging.getLogger(__name__)


class HeadlessBrowser:
    """Невидимый браузер: requests+BeautifulSoup (fallback) или Playwright."""

    def __init__(self) -> None:
        self._session = requests.Session()
        self._session.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"})
        self._current_html: str = ""
        self._current_url: str = ""
        self._playwright_page = None

    def _ensure_playwright(self):
        """Ленивая инициализация Playwright (если установлен)."""
        if self._playwright_page is not None:
            return True
        try:
            from playwright.sync_api import sync_playwright
            self._pw = sync_playwright().start()
            self._browser = self._pw.chromium.launch(headless=True)
            self._playwright_page = self._browser.new_page()
            return True
        except ImportError:
            log.debug("Playwright не установлен — fallback на requests")
            return False
        except Exception as exc:
            log.debug("Playwright init failed: %s", exc)
            return False

    def navigate(self, url: str) -> str:
        """Переход по URL, возвращает текст страницы."""
        if self._ensure_playwright():
            try:
                self._playwright_page.goto(url, timeout=30000)
                self._current_url = self._playwright_page.url
                self._current_html = self._playwright_page.content()
                return self.get_text()
            except Exception as exc:
                log.debug("Playwright navigate failed: %s", exc)
        # Fallback requests
        try:
            resp = self._session.get(url, timeout=30, allow_redirects=True)
            resp.raise_for_status()
            self._current_url = str(resp.url)
            self._current_html = resp.text
            return self.get_text()
        except Exception as exc:
            return f"Ошибка навигации на {url}: {exc}"

    def click(self, selector: str) -> str:
        """Клик по CSS-селектору (только Playwright)."""
        if self._playwright_page:
            try:
                self._playwright_page.click(selector, timeout=10000)
                return "Клик выполнен."
            except Exception as exc:
                return f"Клик не удался: {exc}"
        return "Клик доступен только с Playwright (pip install playwright). " \
               "Fallback: requests не может кликать."

    def fill(self, selector: str, text: str) -> str:
        """Заполнить поле ввода (только Playwright)."""
        if self._playwright_page:
            try:
                self._playwright_page.fill(selector, text, timeout=10000)
                return "Поле заполнено."
            except Exception as exc:
                return f"Заполнение не удалось: {exc}"
        return "Заполнение доступно только с Playwright."

    def get_text(self) -> str:
        """Возвращает видимый текст текущей страницы."""
        try:
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(self._current_html, "html.parser")
            # Удаляем скрипты и стили
            for tag in soup(["script", "style", "meta", "link"]):
                tag.decompose()
            text = soup.get_text(separator="\n", strip=True)
            # Сжимаем пустые строки
            lines = [l.strip() for l in text.splitlines() if l.strip()]
            return "\n".join(lines)
        except ImportError:
            # Без bs4 — грубый regex
            import re
            clean = re.sub(r"<script[^>]*>.*?</script>", "", self._current_html, flags=re.DOTALL)
            clean = re.sub(r"<style[^>]*>.*?</style>", "", clean, flags=re.DOTALL)
            clean = re.sub(r"<[^>]+>", " ", clean)
            return clean[:8000]

    def get_html(self) -> str:
        return self._current_html

    def extract_links(self) -> list[dict[str, str]]:
        """Извлекает все ссылки со страницы."""
        try:
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(self._current_html, "html.parser")
            links = []
            for a in soup.find_all("a", href=True):
                links.append({"text": a.get_text(strip=True)[:80], "href": a["href"]})
            return links[:100]
        except ImportError:
            return []

    def extract_images(self) -> list[str]:
        """URLы всех изображений на странице."""
        try:
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(self._current_html, "html.parser")
            return [img.get("src", "") for img in soup.find_all("img", src=True)][:50]
        except ImportError:
            return []

    def screenshot(self) -> bytes:
        """Скриншот текущей страницы (Playwright)."""
        if self._playwright_page:
            try:
                return self._playwright_page.screenshot(type="png")
            except Exception as exc:
                log.debug("screenshot failed: %s", exc)
        return b""

    def search(self, query: str, engine: str = "duckduckgo") -> str:
        """Поиск через DuckDuckGo (без ключа, requests fallback)."""
        if engine == "duckduckgo":
            url = "https://duckduckgo.com/html/"
            params = {"q": query}
        else:
            url = "https://www.google.com/search"
            params = {"q": query}
        try:
            resp = self._session.get(url, params=params, timeout=15)
            resp.raise_for_status()
            self._current_html = resp.text
            text = self.get_text()
            return text[:5000]
        except Exception as exc:
            return f"Поиск не удался: {exc}"

    def fetch_page(self, url: str) -> str:
        """Простой GET + парсинг текста."""
        try:
            resp = self._session.get(url, timeout=30, allow_redirects=True)
            resp.raise_for_status()
            self._current_html = resp.text
            return self.get_text()
        except Exception as exc:
            return f"Не удалось загрузить {url}: {exc}"

    def http_get(self, url: str, headers: dict[str, str] | None = None) -> str:
        """GET-запрос."""
        try:
            resp = self._session.get(url, headers=headers, timeout=30)
            resp.raise_for_status()
            return resp.text[:10000]
        except Exception as exc:
            return f"HTTP GET {url} не удался: {exc}"

    def http_post(self, url: str, json: Any = None, headers: dict[str, str] | None = None) -> str:
        """POST-запрос."""
        try:
            resp = self._session.post(url, json=json, headers=headers, timeout=30)
            resp.raise_for_status()
            return resp.text[:10000]
        except Exception as exc:
            return f"HTTP POST {url} не удался: {exc}"

    def close(self) -> None:
        """Закрывает Playwright браузер."""
        if self._playwright_page:
            try:
                self._browser.close()
                self._pw.stop()
            except Exception:
                pass
            self._playwright_page = None
