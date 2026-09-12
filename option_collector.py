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

                // 1) 정가 (원래 판매가)
                const originalPrice = prod.salePrice || 0;

                // 2) 실제 기본 할인가격 (benefitsView 우선 적용)
                let discountedBasePrice = 0;
                if (prod.benefitsView && prod.benefitsView.discountedSalePrice) {
                    discountedBasePrice = prod.benefitsView.discountedSalePrice;
                } else {
                    discountedBasePrice = originalPrice;
                }

                return {
                    originalPrice: originalPrice,
                    discountedBasePrice: discountedBasePrice,
                    isSoldOut: prod.isSoldOut || (prod.stockQuantity !== undefined && prod.stockQuantity <= 0),
                    combinations: prod.optionCombinations || []
                };
            }
        """)

        # 데이터 파싱
        if data and data.get("discountedBasePrice", 0) >= 1000:
            disc_base = int(data["discountedBasePrice"])
            orig_base = int(data.get("originalPrice", disc_base))
            combinations = data.get("combinations", [])

            # 단일 상품
            if not combinations:
                extracted_rows.append({
                    "업체구분": target["store"],
                    "상품명": target["name"],
                    "옵션_1단계": "-",
                    "옵션_2단계": "-",
                    "옵션_3단계": "-",
                    "최종_조합옵션명": "단일 상품 (옵션 없음)",
                    "기본정가": orig_base,
                    "기본할인가": disc_base,
                    "옵션추가금": 0,
                    "최종결제가(할인가+옵션)": disc_base,
                    "품절여부": "품절" if data.get("isSoldOut") else "판매중"
                })
                return extracted_rows

            # 다단계 옵션 조합 (1단계 > 2단계 > 3단계)
            for comb in combinations:
                opt1 = str(comb.get("optionName1", "")).strip()
                opt2 = str(comb.get("optionName2", "")).strip() if comb.get("optionName2") else ""
                opt3 = str(comb.get("optionName3", "")).strip() if comb.get("optionName3") else ""

                parts = [p for p in [opt1, opt2, opt3] if p]
                full_option_name = " > ".join(parts) if parts else "기본옵션"

                extra_price = int(comb.get("price", 0))
                final_pay_price = disc_base + extra_price

                stock_qty = comb.get("stockQuantity", 0)
                usable = comb.get("usable", True)
                is_sold_out = "품절" if (stock_qty <= 0 or usable is False) else "판매중"

                extracted_rows.append({
                    "업체구분": target["store"],
                    "상품명": target["name"],
                    "옵션_1단계": opt1 if opt1 else "-",
                    "옵션_2단계": opt2 if opt2 else "-",
                    "옵션_3단계": opt3 if opt3 else "-",
                    "최종_조합옵션명": full_option_name,
                    "기본정가": orig_base,
                    "기본할인가": disc_base,
                    "옵션추가금": extra_price,
                    "최종결제가(할인가+옵션)": final_pay_price,
                    "품절여부": is_sold_out
                })
            return extracted_rows

        if not extracted_rows:
            print(f"       [확인 필요] {target['name']}: 정상 가격/옵션 데이터를 읽어오지 못했습니다.")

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
            print(f"\n[{idx+1}/{total}] {target['store']} - {target['name']} 수집 중...")
            options = fetch_product_options(page, target)
            for row in options:
                row["수집일시"] = now_kst
                all_data.append(row)
                print(f"   [{row['최종_조합옵션명']}] 할인가: {row['기본할인가']:,}원 + 옵션: {row['옵션추가금']:,}원 ➡️ 최종결제가: {row['최종결제가(할인가+옵션)']:,}원 ({row['품절여부']})")
            time.sleep(1.0)

        browser.close()

    if all_data:
        df = pd.DataFrame(all_data)
        df.to_csv(OUTPUT_FILE, index=False, encoding="utf-8-sig")
        print(f"\n[완료] 총 {len(all_data)}개 옵션 조합 데이터가 '{OUTPUT_FILE}'에 저장되었습니다.")
    else:
        print("\n[알림] 수집된 데이터가 없습니다.")

if __name__ == "__main__":
    main()
