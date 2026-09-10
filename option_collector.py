import os
import json
import time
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

def extract_option_prices(page, target):
    url = target["url"]
    extracted_rows = []
    try:
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=20000)
        except Exception:
            page.goto(url, timeout=15000)
            
        time.sleep(1.5)

        state = page.evaluate("""
            () => {
                if (window.__PRELOADED_STATE__) {
                    return window.__PRELOADED_STATE__;
                }
                return null;
            }
        """)

        if not state:
            return []

        product_data = state.get("product", {}).get("A", {})
        if not product_data:
            return []

        base_price = product_data.get("benefitsView", {}).get("discountedSalePrice", 0)
        if not base_price:
            base_price = product_data.get("salePrice", 0)

        combinations = product_data.get("optionCombinations", [])
        if not combinations:
            extracted_rows.append({
                "업체구분": target["store"],
                "상품명": target["name"],
                "옵션명": "단일 상품 (옵션 없음)",
                "기본가": int(base_price),
                "추가금": 0,
                "최종판매가": int(base_price),
                "품절여부": "품절" if product_data.get("isSoldOut", False) else "판매중"
            })
            return extracted_rows

        for comb in combinations:
            opt_names = [str(comb.get(k)) for k in ["optionName1", "optionName2", "optionName3"] if comb.get(k)]
            option_full_name = " / ".join(opt_names) if opt_names else "기본옵션"
            extra_price = comb.get("price", 0)
            final_price = int(base_price) + int(extra_price)
            stock_qty = comb.get("stockQuantity", 0)
            usable = comb.get("usable", True)
            is_sold_out = "품절" if (stock_qty <= 0 or usable is False) else "판매중"

            extracted_rows.append({
                "업체구분": target["store"],
                "상품명": target["name"],
                "옵션명": option_full_name,
                "기본가": int(base_price),
                "추가금": int(extra_price),
                "최종판매가": int(final_price),
                "품절여부": is_sold_out
            })

    except Exception as e:
        print(f"       [오류] {target['name']}: {str(e)}")

    return extracted_rows

def main():
    now_kst = (datetime.now(timezone.utc) + timedelta(hours=9)).strftime("%Y-%m-%d %H:%M:%S")
    all_data = []

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox", "--disable-dev-shm-usage"]
        )

        current_store = None
        context = None
        page = None
        total = len(TARGET_PRODUCTS)

        for idx, target in enumerate(TARGET_PRODUCTS):
            if target["store"] != current_store:
                if page: page.close()
                if context: context.close()

                current_store = target["store"]
                print(f"\n>>> [{current_store}] 세션 초기화...")
                context = browser.new_context(
                    viewport={'width': 1920, 'height': 1080},
                    user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
                    locale="ko-KR",
                    timezone_id="Asia/Seoul"
                )
                load_cookies(context)
                page = context.new_page()
                page.add_init_script("Object.defineProperty(navigator, 'webdriver', { get: () => undefined });")
                time.sleep(1.0)

            print(f"[{idx+1}/{total}] {target['store']} - {target['name']} 옵션 수집 중...")
            options_data = extract_option_prices(page, target)
            for row in options_data:
                row["수집일시"] = now_kst
                all_data.append(row)
                print(f"   - {row['옵션명']}: {row['최종판매가']:,}원 ({row['품절여부']})")
            time.sleep(0.5)

        browser.close()

    if all_data:
        df = pd.DataFrame(all_data)
        df.to_csv(OUTPUT_FILE, index=False, encoding="utf-8-sig")
        print(f"\n[완료] 총 {len(all_data)}개 옵션 가격이 '{OUTPUT_FILE}'에 저장되었습니다.")
    else:
        print("\n[알림] 수집된 옵션 데이터가 없습니다.")

if __name__ == "__main__":
    main()
