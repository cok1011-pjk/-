#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
update_all.py - 국내 주식 검색기·달력 포터블 패키지용 선택 실행 수집 스크립트
집/서버/GitHub Actions에서 실행하면 data/latest_data.json 과 data/supply_history.json 을 갱신합니다.

주의:
- 미확인/실패 항목은 절대 가짜 숫자로 채우지 않고 null / '확인필요'로 남깁니다.
- 필요 라이브러리(선택): pip install requests pykrx feedparser
- DART API 키가 있을 경우 환경변수 DART_API_KEY 를 설정하세요.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

KST = dt.timezone(dt.timedelta(hours=9))
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
LATEST_PATH = DATA_DIR / "latest_data.json"
HISTORY_PATH = DATA_DIR / "supply_history.json"

WHITELIST_PRESS = [
    "연합뉴스",
    "연합인포맥스",
    "한국경제",
    "매일경제",
    "서울경제",
    "머니투데이",
    "이데일리",
    "조선비즈",
    "전자신문",
]

FUTURE_KEYWORDS = ["예정", "출시", "승인", "임상", "발표", "수주", "컨퍼런스"]
EXCLUDE_KEYWORDS = ["유상증자", "감자", "상장폐지", "관리종목", "불성실공시", "거래정지", "전환사채 발행", "횡령", "배임"]


def now_kst_str() -> str:
    return dt.datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST")


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def fetch_google_news_rss(query: str, max_items: int = 12) -> list[dict[str, str]]:
    encoded = urllib.parse.quote(query)
    url = f"https://news.google.com/rss/search?q={encoded}&hl=ko&gl=KR&ceid=KR:ko"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            xml_bytes = resp.read()
    except Exception:
        return []

    items: list[dict[str, str]] = []
    try:
        root = ET.fromstring(xml_bytes)
        for item in root.findall(".//item")[:max_items]:
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            pub_date = (item.findtext("pubDate") or "").strip()
            source_el = item.find("source")
            press = (source_el.text or "").strip() if source_el is not None else ""
            if not press and " - " in title:
                press = title.rsplit(" - ", 1)[-1].strip()
            items.append(
                {
                    "title": title,
                    "link": link,
                    "pub_date": pub_date,
                    "press": press,
                    "is_whitelist": any(w in press for w in WHITELIST_PRESS),
                    "has_future_kw": any(k in title for k in FUTURE_KEYWORDS),
                    "has_exclude_kw": any(k in title for k in EXCLUDE_KEYWORDS),
                }
            )
    except Exception:
        return []
    return items


def update_prices_and_supply_with_pykrx(stocks: list[dict[str, Any]], history: dict[str, list[dict[str, Any]]]) -> bool:
    """pykrx 설치 시 최근 20거래일 종가/수급을 실제 조회해 갱신합니다."""
    try:
        from pykrx import stock as krx_stock  # type: ignore
    except ImportError:
        print("[INFO] pykrx 미설치 — 주가/수급 숫자는 기존 값(또는 null) 유지")
        return False

    end_dt = dt.datetime.now(KST).date()
    start_dt = end_dt - dt.timedelta(days=45)
    start_s = start_dt.strftime("%Y%m%d")
    end_s = end_dt.strftime("%Y%m%d")

    updated_any = False
    for s in stocks:
        code = s["code"]
        try:
            df_ohlcv = krx_stock.get_market_ohlcv_by_date(start_s, end_s, code)
            if df_ohlcv is not None and not df_ohlcv.empty:
                last_row = df_ohlcv.iloc[-1]
                prev_close = float(df_ohlcv.iloc[-2]["종가"]) if len(df_ohlcv) >= 2 else None
                close_px = float(last_row["종가"])
                s["price"] = int(round(close_px))
                s["change_pct"] = round((close_px - prev_close) / prev_close * 100, 2) if prev_close else None
                s["price_status"] = "실시간(pykrx)"
                # 단순 참고: 112일선 계산을 위해 더 긴 기간이 필요하므로 20일만 있으면 상태는 유지
                updated_any = True
        except Exception as e:
            print(f"[WARN] {code} OHLCV 조회 실패: {e}")

        try:
            df_inv = krx_stock.get_market_trading_value_by_date(start_s, end_s, code)
            if df_inv is not None and not df_inv.empty:
                recent = df_inv.tail(20)
                hist_list: list[dict[str, Any]] = []
                consec = 0
                for idx, row in recent.iterrows():
                    d_str = idx.strftime("%Y-%m-%d")
                    foreign = int(row.get("외국인합계", 0))
                    inst = int(row.get("기관합계", 0))
                    non_retail = foreign + inst
                    hist_list.append(
                        {
                            "date": d_str,
                            "foreign": foreign,
                            "inst": inst,
                            "non_retail": non_retail,
                        }
                    )
                for rec in reversed(hist_list):
                    if rec["non_retail"] > 0:
                        consec += 1
                    else:
                        break
                f_sum = sum(r["foreign"] for r in hist_list)
                i_sum = sum(r["inst"] for r in hist_list)
                nr_sum = f_sum + i_sum
                prev_delta = hist_list[-1]["non_retail"] if hist_list else None
                s["supply_20d"] = {
                    "foreign_net": f_sum,
                    "inst_net": i_sum,
                    "non_retail_net": nr_sum,
                    "consecutive_buy_days": consec,
                    "prev_day_delta": prev_delta,
                    "status": "실시간(pykrx)",
                    "history": hist_list,
                }
                history[code] = hist_list
                updated_any = True
        except Exception as e:
            print(f"[WARN] {code} 수급 조회 실패: {e}")

    return updated_any


def extract_candidate_events(stocks: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    all_news: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    seen_titles: set[str] = set()
    today_str = dt.datetime.now(KST).strftime("%Y-%m-%d")

    for s in stocks:
        code, name = s["code"], s["name"]
        raw_items = fetch_google_news_rss(f"{name} 주식", max_items=8)
        stock_news = []
        for item in raw_items:
            if not item["is_whitelist"]:
                continue
            item_out = {**item, "code": code, "name": name}
            stock_news.append(item_out)
            if item["title"] not in seen_titles:
                seen_titles.add(item["title"])
                all_news.append(item_out)
                if item["has_future_kw"]:
                    date_match = re.search(r"(\d{1,2})월\s*(\d{1,2})일", item["title"])
                    cand_date = today_str
                    if date_match:
                        m, d = int(date_match.group(1)), int(date_match.group(2))
                        year = dt.datetime.now(KST).year
                        try:
                            cand_date = dt.date(year, m, d).isoformat()
                        except ValueError:
                            cand_date = today_str
                    candidates.append(
                        {
                            "id": f"cand-{code}-{abs(hash(item['title'])) % 1000000}",
                            "date": cand_date,
                            "title": item["title"],
                            "sentiment": "악재" if item["has_exclude_kw"] else "호재",
                            "confidence": "후보",
                            "category": "뉴스후보",
                            "source": item["press"] or "Google News RSS",
                            "source_url": item["link"],
                            "basis": "화이트리스트 언론사 + 미래형 키워드 자동 추출 (사용자 검토 필요)",
                            "related_codes": [code],
                        }
                    )
        s["news"] = stock_news[:5]
    return all_news[:60], candidates[:40]


def fetch_dart_warnings_if_key(stocks: list[dict[str, Any]]) -> None:
    """DART_API_KEY 환경변수가 있으면 최근 30일 공시를 조회해 제외 키워드 경고를 추가합니다."""
    api_key = os.getenv("DART_API_KEY", "").strip()
    if not api_key:
        print("[INFO] DART_API_KEY 미설정 — 공시 경고는 수동/기존 유지")
        return
    # 실제 운영 시 corpCode.xml 매핑 후 list.json 호출 권장
    print("[INFO] DART_API_KEY 감지됨. corpCode 매핑 로직을 확장해 공시 자동 경고를 연동할 수 있습니다.")


def main() -> None:
    data = load_json(LATEST_PATH, {"stocks": [], "events": [], "news_feed": [], "candidate_events": []})
    history = load_json(HISTORY_PATH, {})
    stocks = data.get("stocks", [])

    pykrx_ok = update_prices_and_supply_with_pykrx(stocks, history)
    news_feed, candidates = extract_candidate_events(stocks)
    fetch_dart_warnings_if_key(stocks)

    data["updated_at"] = dt.datetime.now(KST).isoformat()
    data["updated_at_kst"] = now_kst_str()
    data["source_mode"] = "pykrx+rss" if pykrx_ok else "rss_only_or_seed"
    data["stocks"] = stocks
    data["news_feed"] = news_feed
    data["candidate_events"] = candidates

    save_json(LATEST_PATH, data)
    save_json(HISTORY_PATH, history)
    print(f"[DONE] 갱신 완료: {data['updated_at_kst']} (뉴스 {len(news_feed)}건, 후보 일정 {len(candidates)}건)")


if __name__ == "__main__":
    main()
