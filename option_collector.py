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

def fetch_product_options(page, target):
    url = target["url"]
    captured_data = {"product": None}

    # 브라우저 내부에서 오가는 네트워크 응답 중 상품 상세 API 응답 캡처
    def handle_response(response):
        if "/i/v1/products/" in response.url and response.status == 200:
            try:
                captured_data["product"] = response.json()
            except Exception:
                pass

    page.on("response", handle_response)

    try:
        page.goto(url, wait_until="commit", timeout=20000)
        
        # API 응답 도착 대기 (최대 5초)
        start_t = time.time()
        while captured_data["product"] is None and (time.time() - start_t) < 5.0:
            time.sleep(0.3)

        # 응답 가로채기 실패 시 브라우저 내장 window.__PRELOADED_STATE__ 체크
        product_data = captured_data["product"]
        if not product_data:
            state_data = page.evaluate("""
                () => {
                    try {
                        if (window.__PRELOADED_STATE__ && window.__PRELOADED_STATE__.product) {
                            const p = window.__PRELOADED_STATE__.product;
                            return p.A || Object.values(p)[0] || null;
                        }
                    } catch(e) {}
                    return null;
                }
            """)
            if state_data:
                product_data = state_data

        if not product_data:
            print(f"       [확인 필요] {target['name']}: 옵션 데이터를 찾지 못했습니다.")
            return []

        benefits = product_data.get("benefitsView", {})
        base_price = benefits.get("discountedSalePrice") or product_data.get("salePrice", 0)
        combinations = product_data.get("optionCombinations", [])
        extracted_rows = []

        # 단일 상품 (옵션 없음)
        if not combinations:
            is_sold_out = "품절" if (product_data.get("isSoldOut", False) or product_data.get("stockQuantity", 1) <= 0) else "판매중"
            extracted_rows.append({
                "업체구분": target["store"],
                "상품명": target["name"],
                "옵션명": "단일 상품 (옵션 없음)",
                "기본가": int(base_price),
                "추가금": 0,
                "최종판매가": int(base_price),
                "품절여부": is_sold_out
            })
            return extracted_rows

        # 옵션 목록 파싱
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

        return extracted_rows

    except Exception as e:
        print(f"       [오류] {target['name']}: {str(e)}")
        return []
    finally:
        page.remove_listener("response", handle_response)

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
