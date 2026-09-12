import os
import json
import time
import re
import pandas as pd
from datetime import datetime, timezone, timedelta
from playwright.sync_api import sync_playwright

COOKIE_FILE = "cookies.json"
OUTPUT_FILE = "option_prices_summary.csv"

# 옵션별 가격 추적 대상 리스트
TARGET_PRODUCTS = [
    {"store": "일리스토어", "name": "18캡슐 팩 인텐소", "url": "https://smartstore.naver.com/illycafe/products/8253413930"},
    {"store": "일리스토어", "name": "호환 일리 클라시코 100개", "url": "https://smartstore.naver.com/illycafe/products/7147949613"},
    {"store": "일리야", "name": "18캡슐 팩 클라시코 2개 세트", "url": "https://smartstore.naver.com/illyya/products/9470697135"},
    {"store": "일리야", "name": "호환 일리 인텐소 10캡슐", "url": "https://smartstore.naver.com/illyya/products/488297457"},
    {"store": "일리천국", "name": "18캡슐 팩 인텐소", "url": "https://smartstore.naver.com/illyheaven/products/6123342340"},
    {"store": "일리천국", "name": "호환 일리 클라시코 100개", "url": "https://smartstore.naver.com/illyheaven/products/8325144421"}
]

def load_cookies(context):
    if os.path.exists(COOKIE_FILE):
        try:
            with open(COOKIE_FILE, "r", encoding="utf-8") as f:
                cookies = json.load(f)
                valid = []
                for c in cookies:
                    item = {
                        "name": c.get("name"),
                        "value": c.get("value"),
                        "domain": c.get("domain"),
                        "path": c.get("path", "/")
                    }
                    if "secure" in c: item["secure"] = bool(c["secure"])
                    if "httpOnly" in c: item["httpOnly"] = bool(c["httpOnly"])
                    valid.append(item)
                context.add_cookies(valid)
        except Exception:
            pass

def fetch_product_options(page, target):
    url = target["url"]
    extracted_rows = []

    try:
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        time.sleep(2.5)

        # 1. 브라우저 전역 스크립트 상태 객체에서 옵션 데이터 자동 검색
        parsed_data = page.evaluate("""
            () => {
                let state = window.__PRELOADED_STATE__;
                if (!state) {
                    const scripts = Array.from(document.querySelectorAll('script'));
                    for (const s of scripts) {
                        const txt = s.textContent || '';
                        if (txt.includes('__PRELOADED_STATE__')) {
                            const m = txt.match(/__PRELOADED_STATE__\\s*=\\s*({.+?});/);
                            if (m) {
                                try { state = JSON.parse(m[1]); break; } catch(e) {}
                            }
                        }
                    }
                }
                if (!state) return null;

                // product 하위 객체 탐색
                let product = null;
                if (state.product) {
                    for (const k of Object.keys(state.product)) {
                        const val = state.product[k];
                        if (val && (val.optionCombinations || val.benefitsView || val.salePrice)) {
                            product = val;
                            break;
                        }
                    }
                }

                // product 직접 못 찾을 경우 A 객체 체크
                if (!product && state.product && state.product.A) {
                    product = state.product.A;
                }

                if (!product) return null;

                const benefits = product.benefitsView || {};
                const basePrice = benefits.discountedSalePrice || product.salePrice || 0;
                const combinations = product.optionCombinations || [];
                const isSoldOut = product.isSoldOut || (product.stockQuantity !== undefined && product.stockQuantity <= 0);

                return {
                    basePrice: basePrice,
                    isSoldOut: isSoldOut,
                    combinations: combinations
                };
            }
        """)

        # 2. 파싱 성공 시 데이터 조합
        if parsed_data and (parsed_data.get("basePrice") or parsed_data.get("combinations")):
            base_price = int(parsed_data.get("basePrice", 0))
            combinations = parsed_data.get("combinations", [])

            if not combinations:
                extracted_rows.append({
                    "업체구분": target["store"],
                    "상품명": target["name"],
                    "옵션명": "단일 상품 (옵션 없음)",
                    "기본가": base_price,
                    "추가금": 0,
                    "최종판매가": base_price,
                    "품절여부": "품절" if parsed_data.get("isSoldOut") else "판매중"
                })
                return extracted_rows

            for comb in combinations:
                opt_names = [str(comb.get(k)) for k in ["optionName1", "optionName2", "optionName3"] if comb.get(k)]
                option_full_name = " / ".join(opt_names) if opt_names else "기본옵션"
                extra_price = int(comb.get("price", 0))
                final_price = base_price + extra_price
                stock_qty = comb.get("stockQuantity", 0)
                usable = comb.get("usable", True)
                is_sold_out = "품절" if (stock_qty <= 0 or usable is False) else "판매중"

                extracted_rows.append({
                    "업체구분": target["store"],
                    "상품명": target["name"],
                    "옵션명": option_full_name,
                    "기본가": base_price,
                    "추가금": extra_price,
                    "최종판매가": final_price,
                    "품절여부": is_sold_out
                })
            return extracted_rows

        # 3. 브라우저 상태 실패 시 화면 DOM 직접 읽기 (Fallback)
        print(f"       [DOM 탐색 진행] {target['name']}")
        price_elem = page.query_selector("._1LY7DqCnwR, ._2-uvQuRWdq, span strong")
        base_price_dom = 0
        if price_elem:
            cleaned = re.sub(r'[^0-9]', '', price_elem.inner_text())
            if cleaned: base_price_dom = int(cleaned)

        option_items = page.query_selector_all("ul[role='listbox'] li, select option")
        if option_items:
            for item in option_items:
                txt = item.inner_text().strip()
                if not txt or "선택" in txt: continue
                
                extra = 0
                extra_match = re.search(r'\(([+-]?[\d,]+)원\)', txt)
                if extra_match:
                    extra = int(re.sub(r'[^0-9-]', '', extra_match.group(1)))
                
                is_out = "품절" if "품절" in txt else "판매중"
                clean_opt = re.sub(r'\(.*?\)', '', txt).strip()

                extracted_rows.append({
                    "업체구분": target["store"],
                    "상품명": target["name"],
                    "옵션명": clean_opt,
                    "기본가": base_price_dom,
                    "추가금": extra,
                    "최종판매가": base_price_dom + extra,
                    "품절여부": is_out
                })

        if not extracted_rows and base_price_dom > 0:
            extracted_rows.append({
                "업체구분": target["store"],
                "상품명": target["name"],
                "옵션명": "단일 상품 (옵션 없음)",
                "기본가": base_price_dom,
                "추가금": 0,
                "최종판매가": base_price_dom,
                "품절여부": "판매중"
            })

        if not extracted_rows:
            print(f"       [확인 필요] {target['name']}: 옵션 데이터를 찾지 못했습니다.")

        return extracted_rows

    except Exception as e:
        print(f"       [오류] {target['name']}: {str(e)}")
        return []

def main():
    now_kst = (datetime.now(timezone.utc) + timedelta(hours=9)).strftime("%Y-%m-%d %H:%M:%S")
    all_data = []

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-dev-shm-usage"
            ]
        )

        context = browser.new_context(
            viewport={'width': 1920, 'height': 1080},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
            locale="ko-KR",
            timezone_id="Asia/Seoul"
        )
        load_cookies(context)
        page = context.new_page()
        page.add_init_script("Object.defineProperty(navigator, 'webdriver', { get: () => undefined });")

        total = len(TARGET_PRODUCTS)
        for idx, target in enumerate(TARGET_PRODUCTS):
            print(f"[{idx+1}/{total}] {target['store']} - {target['name']} 수집 중...")
            options = fetch_product_options(page, target)
            for row in options:
                row["수집일시"] = now_kst
                all_data.append(row)
                print(f"   - {row['옵션명']}: {row['최종판매가']:,}원 ({row['품절여부']})")
            time.sleep(1.0)

        browser.close()

    if all_data:
        df = pd.DataFrame(all_data)
        df.to_csv(OUTPUT_FILE, index=False, encoding="utf-8-sig")
        print(f"\n[완료] 총 {len(all_data)}개 옵션 데이터가 '{OUTPUT_FILE}'에 저장되었습니다.")
    else:
        print("\n[알림] 수집된 데이터가 없습니다.")

if __name__ == "__main__":
    main()
