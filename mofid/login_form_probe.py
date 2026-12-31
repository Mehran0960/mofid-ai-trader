"""Read-only inspection of the current Mofid unified-login form.

This probe does not enter credentials, submit the login form, or inspect input
values. It reports only static field metadata needed to maintain the browser
adapter after authentication-page changes.
"""
from __future__ import annotations

import json
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

LOGIN_URL = "https://login.emofid.com/Login"


def inspect_login_form(page) -> dict:
    page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=30_000)
    page.locator("form").first.wait_for(state="visible", timeout=15_000)
    result = page.evaluate(
        """() => {
          const visible = el => {
            const s = getComputedStyle(el);
            const r = el.getBoundingClientRect();
            return s.display !== 'none' && s.visibility !== 'hidden' &&
              r.width > 0 && r.height > 0;
          };
          const safeUrl = raw => {
            try {
              const u = new URL(raw, location.href);
              return {host:u.hostname, path:u.pathname};
            } catch (_) { return {host:'', path:''}; }
          };
          const inputs = [...document.querySelectorAll('input')].slice(0,40).map(el => ({
            id: el.id || '',
            name: el.name || '',
            type: (el.type || '').toLowerCase(),
            placeholder: el.getAttribute('placeholder') || '',
            autocomplete: el.getAttribute('autocomplete') || '',
            aria_label: el.getAttribute('aria-label') || '',
            required: !!el.required,
            visible: visible(el)
          }));
          const forms = [...document.querySelectorAll('form')].slice(0,10).map(f => ({
            method: (f.method || '').toUpperCase(),
            action: safeUrl(f.action)
          }));
          const buttons = [...document.querySelectorAll('button, input[type="submit"], input[type="button"]')]
            .filter(visible).slice(0,20).map(el => ({
              tag: el.tagName.toLowerCase(),
              type: el.getAttribute('type') || '',
              text: (el.innerText || el.value || el.textContent || '').replace(/\\s+/g,' ').trim().slice(0,80),
              disabled: !!el.disabled
            }));
          const bodyText = (document.body?.innerText || '').toLowerCase();
          const indicators = {
            captcha_word: /captcha|کپچا/.test(bodyText),
            security_code_word: /کد امنیتی|عبارت امنیتی/.test(bodyText),
            one_time_code_word: /رمز یکبارمصرف|کد یکبارمصرف|one.?time|otp/.test(bodyText),
            verification_word: /تأیید هویت|تایید هویت|احراز هویت|verification/.test(bodyText),
            password_error_word: /کلمه عبور.*(اشتباه|صحیح نیست)|رمز.*(اشتباه|صحیح نیست)/.test(bodyText),
            username_error_word: /نام کاربری.*(اشتباه|صحیح نیست)/.test(bodyText),
            blocked_word: /مسدود|قفل شده|تلاش بیش از حد/.test(bodyText)
          };
          const imgMeta = [...document.querySelectorAll('img')].slice(0,40).map(el => ({
            alt: el.alt || '',
            id: el.id || '',
            class_name: typeof el.className === 'string' ? el.className.slice(0,80) : '',
            visible: visible(el)
          }));
          return {
            title: document.title || '',
            url: {host:location.hostname, path:location.pathname},
            inputs,
            forms,
            buttons,
            indicators,
            images: imgMeta,
            iframe_count: document.querySelectorAll('iframe').length
          };
        }"""
    )
    if not isinstance(result, dict):
        raise RuntimeError("LOGIN_FORM_SCHEMA_INVALID")
    return result


def main() -> int:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", headless=True)
        try:
            page = browser.new_page(locale="fa-IR", timezone_id="Asia/Tehran")
            page.set_default_timeout(10_000)
            result = inspect_login_form(page)
            print("RESULT=MOFID_LOGIN_FORM_INSPECTED")
            print("LOGIN_FORM_METADATA_JSON=" + json.dumps(
                result, ensure_ascii=False, sort_keys=True
            ))
            print("CREDENTIALS_ENTERED=false")
            print("LOGIN_SUBMITTED=false")
            return 0
        except Exception as exc:
            code = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in str(exc).upper())
            print("RESULT=" + (code[:100] or "LOGIN_FORM_INSPECTION_FAILED"))
            print("CREDENTIALS_ENTERED=false")
            print("LOGIN_SUBMITTED=false")
            return 2
        finally:
            browser.close()


if __name__ == "__main__":
    raise SystemExit(main())
