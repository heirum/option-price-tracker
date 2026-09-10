import os
import json
import time
import re
import pandas as pd
import requests
from datetime import datetime, timezone, timedelta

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

def extract_product_id(url):
    match = re.search(r'/products/(\d+)', url)
    return match.group(1) if match else None

def get_option_prices_api(target, session):
    product_id = extract_product_id(target["url"])
    if not product_id:
        print(f"       [오류] {target['name']}: 상품 번호를 URL에서 찾을 수 없습니다.")
        return []

    api_url = f"https://smartstore.naver.com/i/v1/products/{product_id}"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "Referer": target["url"],
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
    }

    try:
        res = session.get(api_url, headers=headers, timeout=10)
        if res.status_code != 200:
            print(f"       [확인 필요] {target['name']}: API 응답 코드 {res.status_code}")
            return []

        data = res.json()
        benefits = data.get("benefitsView", {})
        base_price = benefits.get("discountedSalePrice") or data.get("salePrice", 0)

        combinations = data.get("optionCombinations", [])
        extracted_rows = []

        # 옵션이 없는 단일상품
        if not combinations:
            is_sold_out = "품절" if (data.get("isSoldOut", False) or data.get("stockQuantity", 1) <= 0) else "판매중"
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

        # 옵션 조합 파싱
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

def main():
    now_kst = (datetime.now(timezone.utc) + timedelta(hours=9)).strftime("%Y-%m-%d %H:%M:%S")
    all_data = []
    
    session = requests.Session()
    total = len(TARGET_PRODUCTS)

    for idx, target in enumerate(TARGET_PRODUCTS):
        print(f"[{idx+1}/{total}] {target['store']} - {target['name']} 옵션 수집 중...")
        options_data = get_option_prices_api(target, session)
        for row in options_data:
            row["수집일시"] = now_kst
            all_data.append(row)
            print(f"   - {row['옵션명']}: {row['최종판매가']:,}원 ({row['품절여부']})")
        time.sleep(0.5)

    if all_data:
        df = pd.DataFrame(all_data)
        df.to_csv(OUTPUT_FILE, index=False, encoding="utf-8-sig")
        print(f"\n[완료] 총 {len(all_data)}개 옵션 가격이 '{OUTPUT_FILE}'에 저장되었습니다.")
    else:
        print("\n[알림] 수집된 옵션 데이터가 없습니다.")

if __name__ == "__main__":
    main()
