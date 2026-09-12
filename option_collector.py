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
        time.sleep(3.0)

        # 1. 브라우저 메모리의 state 객체에서 상품/옵션/가격 정확히 탐색
        data = page.evaluate("""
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
                if (!state || !state.product) return null;

                let prod = state.product.A;
                if (!prod) {
                    for (const k of Object.keys(state.product)) {
                        if (state.product[k] && typeof state.product[k] === 'object') {
                            prod = state.product[k];
                            if (prod.optionCombinations || prod.benefitsView || prod.salePrice) break;
                        }
                    }
                }
                if (!prod) return null;

                // 할인 판매가 우선 탐색
                let basePrice = 0;
                if (prod.benefitsView && prod.benefitsView.discountedSalePrice) {
                    basePrice = prod.benefitsView.discountedSalePrice;
                } else if (prod.salePrice) {
                    basePrice = prod.salePrice;
                }

                const combinations = prod.optionCombinations || [];
                const isSoldOut = prod.isSoldOut || (prod.stockQuantity !== undefined && prod.stockQuantity <= 0);

                return {
                    basePrice: basePrice,
                    isSoldOut: isSoldOut,
                    combinations: combinations
                };
            }
        """)

        # 2. state 데이터가 확보되었고 기본가가 정상(1,000원 이상)인 경우
        if data and data.get("basePrice", 0) >= 1000:
            base_price = int(data["basePrice"])
            combinations = data.get("combinations", [])

            if not combinations:
                extracted_rows.append({
                    "업체구분": target["store"],
                    "상품명": target["name"],
                    "옵션명": "단일 상품 (옵션 없음)",
                    "기본가": base_price,
                    "추가금": 0,
                    "최종판매가": base_price,
                    "품절여부": "품절" if data.get("isSoldOut") else "판매중"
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

        # 3. Fallback: 실제 네이버 스마트스토어 메인 가격 태그 정밀 추출
        print(f"       [DOM 정밀 탐색 진행] {target['name']}")
        base_price_dom = 0
        
        # 스마트스토어의 실제 메인 가격 셀렉터들
        selectors = [
            "span._1LY7DqCnwR",
            "strong._2-uvQuRWdq",
            "span[class*='discountedSalePrice']",
            "span[class*='Price_price'] em",
            "div[class*='ProductSummary'] strong"
        ]
        for sel in selectors:
            elem = page.query_selector(sel)
            if elem:
                txt = elem.inner_text().strip()
                num = re.sub(r'[^0-9]', '', txt)
                if num and int(num) >= 1000:
                    base_price_dom = int(num)
                    break

        # 옵션 리스트 추출
        option_elements = page.query_selector_all("ul[role='listbox'] li a, select option")
        if option_elements:
            for item in option_elements:
                txt = item.inner_text().strip()
                if not txt or "선택" in txt:
                    continue

                extra = 0
                extra_match = re.search(r'\(([+-]?[\d,]+)원\)', txt)
                if extra_match:
                    extra = int(re.sub(r'[^0-9-]', '', extra_match.group(1)))

                is_out = "품절" if "품절" in txt else "판매중"
                clean_opt = re.sub(r'\(.*?\)', '', txt).strip()

                final_price = (base_price_dom + extra) if base_price_dom > 0 else 0
                extracted_rows.append({
                    "업체구분": target["store"],
                    "상품명": target["name"],
                    "옵션명": clean_opt,
                    "기본가": base_price_dom,
                    "추가금": extra,
                    "최종판매가": final_price,
                    "품절여부": is_out
                })

        if not extracted_rows and base_price_dom >= 1000:
            extracted_rows.append({
                "업체구분": target["store"],
                "상품명": target["name"],
                "옵션명": "단일 상품 (옵션 없음)",
                "기본가": base_price_dom,
                "추가금": 0,
                "최종판매가": base_price_dom,
                "품절여부": "판매중"
            })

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
