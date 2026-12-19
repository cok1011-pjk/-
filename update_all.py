#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
종목검색기 클라우드 자동 갱신 스크립트 (v4)
- pykrx로 일봉 OHLCV(~480거래일) + 20영업일 수급·외인지분율·시가총액을 수집합니다.
- 외부 유료 API 키 없이 표준 라이브러리(urllib + xml.etree.ElementTree)만으로:
  1) 삼프로TV & 주식단테 공개 YouTube RSS 최신 영상 목록 수집
  2) Google News RSS(한국어) 당일 증시·종목별 최근 뉴스 수집 및 투명한 키워드 감성 분류
  3) 오늘(KST) 일정(events[today_key]) 및 종목별 최신 뉴스·영상 매칭 업데이트
- 휴장일/네트워크 실패 시 가짜 데이터 생성 없이 기존 data/latest_data.json 값을 보존합니다.
"""

from __future__ import annotations

import html
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

try:
    from pykrx import stock as krx
except ImportError:
    krx = None
    print("[WARN] pykrx 미설치 — 뉴스·유튜브 RSS만 갱신합니다.", file=sys.stderr)

KST = timezone(timedelta(hours=9))
OUTPUT_PATH = Path("data/latest_data.json")
USER_AGENT = "Mozilla/5.0 (compatible; StockScreenerBot/4.0; +https://github.com/)"

# 검증된 공식 YouTube 채널 ID
YOUTUBE_CHANNELS: Dict[str, Dict[str, str]] = {
    "sampro": {
        "name": "삼프로TV 3PROTV",
        "channel_id": "UChlv4GSd7OQl3js-jkLOnFA",
    },
    "dante": {
        "name": "주식단테",
        "channel_id": "UC6ij59Gy_HnqO4pFu9A_zgQ",
    },
}

TARGET_TICKERS: List[Dict[str, Any]] = [
    {"code": "290550", "name": "디케이티", "market": "KOSDAQ", "sector": "반도체·IT부품(AI/디바이스)", "pattern": "yeok", "tech": "단테추천", "keywords": ["디케이티", "IT부품", "AI안경", "AI 안경", "CES", "마이크론", "반도체"]},
    {"code": "121600", "name": "나노신소재", "market": "KOSDAQ", "sector": "2차전지 소재(CNT 도전재)", "pattern": "odori", "tech": "오돌이", "keywords": ["나노신소재", "2차전지", "이차전지", "CNT", "ESS", "전고체"]},
    {"code": "322000", "name": "HD현대에너지솔루션", "market": "KOSPI", "sector": "신재생·전력/에너지", "pattern": "yeok", "tech": "역매공파", "keywords": ["HD현대에너지솔루션", "에너지솔루션", "태양광", "전력", "신재생", "데이터센터"]},
    {"code": "096530", "name": "씨젠", "market": "KOSDAQ", "sector": "바이오·진단", "pattern": "yeok", "tech": "단테추천", "keywords": ["씨젠", "바이오", "헬스케어", "진단", "JP모건"]},
    {"code": "328130", "name": "루닛", "market": "KOSDAQ", "sector": "AI 의료·바이오", "pattern": "yeok", "tech": "역매공파", "keywords": ["루닛", "AI의료", "의료AI", "바이오", "헬스케어", "JP모건"]},
    {"code": "352820", "name": "하이브", "market": "KOSPI", "sector": "엔터·미디어", "pattern": "yeok", "tech": "역매공파", "keywords": ["하이브", "엔터", "BTS", "한한령", "K팝"]},
    {"code": "373220", "name": "LG에너지솔루션", "market": "KOSPI", "sector": "2차전지 대형주(ESS·배터리)", "pattern": "odori", "tech": "오돌이", "keywords": ["LG에너지솔루션", "LG엔솔", "2차전지", "이차전지", "배터리", "ESS"]},
    {"code": "003670", "name": "포스코퓨처엠", "market": "KOSPI", "sector": "2차전지 소재(양극재·음극재)", "pattern": "odori", "tech": "오돌이", "keywords": ["포스코퓨처엠", "양극재", "음극재", "2차전지", "이차전지"]},
    {"code": "068270", "name": "셀트리온", "market": "KOSPI", "sector": "바이오 대형주", "pattern": "yeok", "tech": "단테추천", "keywords": ["셀트리온", "바이오", "헬스케어", "JP모건", "시밀러"]},
    {"code": "066570", "name": "LG전자", "market": "KOSPI", "sector": "AI 가전·냉각공조(HVAC)·전장", "pattern": "yeok", "tech": "역매공파", "keywords": ["LG전자", "냉각", "공조", "HVAC", "전장", "CES"]},
    {"code": "036810", "name": "에프에스티", "market": "KOSDAQ", "sector": "반도체 장비·EUV 펠리클", "pattern": "odori", "tech": "오돌이", "keywords": ["에프에스티", "EUV", "펠리클", "반도체", "소부장"]},
    {"code": "247540", "name": "에코프로비엠", "market": "KOSDAQ", "sector": "2차전지 양극재", "pattern": "odori", "tech": "오돌이", "keywords": ["에코프로비엠", "에코프로", "양극재", "2차전지", "이차전지"]},
]

# 투명한 키워드 기반 감성 분류 사전
POSITIVE_KEYWORDS = [
    "상승", "강세", "수주", "계약", "호실적", "실적 개선", "흑자", "신고가",
    "급등", "반등", "돌파", "확대", "출시", "승인", "서프라이즈", "회복", "목표가 상향"
]
NEGATIVE_KEYWORDS = [
    "하락", "급락", "약세", "적자", "부진", "우려", "리스크", "제재",
    "리콜", "소송", "목표가 하향", "하향", "중단", "폭락", "급감"
]
NEUTRAL_PHRASES = ["금리 인상 제외", "인상 제외", "우려 해소", "리스크 완화"]


def round_krw(price: float) -> int:
    if price < 5000:
        step = 5
    elif price < 20000:
        step = 10
    elif price < 50000:
        step = 50
    elif price < 200000:
        step = 100
    else:
        step = 500
    return int(round(price / step) * step)


def clean_text(raw: Optional[str]) -> str:
    if not raw:
        return ""
    s = html.unescape(str(raw))
    s = re.sub(r"<[^>]+>", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def http_get_text(url: str, timeout: int = 8) -> Optional[str]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return raw.decode("utf-8", errors="replace")
    except Exception as exc:
        print(f"[WARN] HTTP 요청 실패 ({url[:90]}...): {exc}", file=sys.stderr)
        return None


def classify_sentiment(title: str) -> str:
    """키워드 기반 자동 분류 (긍정/유의/중립)"""
    t = clean_text(title)
    for phrase in NEUTRAL_PHRASES:
        t = t.replace(phrase, "")
    pos_hits = sum(1 for kw in POSITIVE_KEYWORDS if kw in t)
    neg_hits = sum(1 for kw in NEGATIVE_KEYWORDS if kw in t)
    if pos_hits > neg_hits:
        return "긍정"
    if neg_hits > pos_hits:
        return "유의"
    return "중립"


def _parse_dt_to_kst_date(raw_dt: str) -> Optional[datetime]:
    if not raw_dt:
        return None
    s = raw_dt.strip()
    try:
        # ISO 8601 (YouTube RSS)
        if "T" in s:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            return dt.astimezone(KST)
    except Exception:
        pass
    try:
        # RFC 2822 (Google News RSS)
        dt = parsedate_to_datetime(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(KST)
    except Exception:
        return None


def parse_youtube_rss(xml_text: str, now_kst: datetime, max_items: int = 5) -> List[Dict[str, str]]:
    """YouTube 공식 Atom RSS XML 파싱 → [{title, published, dateLabel, url}]"""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        print(f"[WARN] YouTube RSS XML 파싱 실패: {exc}", file=sys.stderr)
        return []

    ns = {"atom": "http://www.w3.org/2005/Atom"}
    items: List[Dict[str, str]] = []
    cutoff = now_kst - timedelta(days=7)

    for entry in root.findall("atom:entry", ns):
        title_el = entry.find("atom:title", ns)
        pub_el = entry.find("atom:published", ns)
        link_el = entry.find("atom:link", ns)
        title = clean_text(title_el.text if title_el is not None else "")
        url = (link_el.attrib.get("href", "") if link_el is not None else "").strip()
        if not title or not url.startswith(("https://", "http://")):
            continue

        dt_kst = _parse_dt_to_kst_date(pub_el.text if pub_el is not None else "")
        pub_date = dt_kst.strftime("%Y-%m-%d") if dt_kst else ""
        date_label = dt_kst.strftime("%m/%d") if dt_kst else ""
        items.append({
            "title": title,
            "published": pub_date,
            "dateLabel": date_label,
            "url": url,
            "_recent": "1" if (dt_kst is None or dt_kst >= cutoff) else "0",
        })

    recent_only = [it for it in items if it["_recent"] == "1"]
    selected = (recent_only if recent_only else items)[:max_items]
    for it in selected:
        it.pop("_recent", None)
    return selected


def parse_google_news_rss(xml_text: str, max_items: int = 3) -> List[Dict[str, str]]:
    """Google News RSS XML 파싱 → [{title, published, dateLabel, url, sentiment}]"""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        print(f"[WARN] Google News RSS XML 파싱 실패: {exc}", file=sys.stderr)
        return []

    results: List[Dict[str, str]] = []
    for item in root.findall("./channel/item"):
        title = clean_text(item.findtext("title"))
        link = clean_text(item.findtext("link"))
        pub_raw = clean_text(item.findtext("pubDate"))
        if not title or not link.startswith(("https://", "http://")):
            continue
        dt_kst = _parse_dt_to_kst_date(pub_raw)
        pub_date = dt_kst.strftime("%Y-%m-%d") if dt_kst else ""
        date_label = dt_kst.strftime("%m/%d") if dt_kst else ""
        results.append({
            "title": title,
            "published": pub_date,
            "dateLabel": date_label,
            "url": link,
            "sentiment": classify_sentiment(title),
        })
        if len(results) >= max_items:
            break
    return results


def fetch_latest_youtube_videos(now_kst: datetime, existing_videos: Dict[str, Any]) -> Dict[str, List[Dict[str, str]]]:
    out: Dict[str, List[Dict[str, str]]] = {
        "sampro": list(existing_videos.get("sampro", [])) if isinstance(existing_videos, dict) else [],
        "dante": list(existing_videos.get("dante", [])) if isinstance(existing_videos, dict) else [],
    }
    for key, info in YOUTUBE_CHANNELS.items():
        rss_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={info['channel_id']}"
        xml_text = http_get_text(rss_url, timeout=8)
        if xml_text:
            parsed = parse_youtube_rss(xml_text, now_kst, max_items=5)
            if parsed:
                out[key] = parsed
                print(f"[OK] YouTube RSS {info['name']}: {len(parsed)}개 수집")
            else:
                print(f"[WARN] YouTube RSS {info['name']}: 파싱 결과 0건 → 기존 값 보존", file=sys.stderr)
        else:
            print(f"[WARN] YouTube RSS {info['name']}: 조회 실패 → 기존 값 보존", file=sys.stderr)
        time.sleep(0.35)
    return out


def fetch_google_news(query: str, max_items: int = 3) -> List[Dict[str, str]]:
    encoded_q = urllib.parse.quote(query, safe="")
    url = f"https://news.google.com/rss/search?q={encoded_q}&hl=ko&gl=KR&ceid=KR:ko"
    xml_text = http_get_text(url, timeout=8)
    if not xml_text:
        return []
    return parse_google_news_rss(xml_text, max_items=max_items)


def match_latest_video_for_stock(videos: List[Dict[str, str]], keywords: List[str]) -> Optional[Dict[str, str]]:
    for v in videos:
        title = v.get("title", "")
        if any(kw and kw.lower() in title.lower() for kw in keywords):
            return v
    return None


def compute_broadcast_updated_at(latest_videos: Dict[str, List[Dict[str, str]]], fallback_date: str) -> str:
    dates: List[str] = []
    for arr in latest_videos.values():
        if isinstance(arr, list):
            for v in arr:
                p = str(v.get("published", "")).strip()
                if re.match(r"^\d{4}-\d{2}-\d{2}$", p):
                    dates.append(p)
    if dates:
        return max(dates).replace("-", ".")
    return fallback_date.replace("-", ".")


def load_existing() -> Dict[str, Any]:
    if OUTPUT_PATH.exists():
        try:
            with OUTPUT_PATH.open("r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except Exception as exc:
            print(f"[WARN] 기존 {OUTPUT_PATH} 로드 실패: {exc}", file=sys.stderr)
    return {}


def get_last_business_date(now_kst: datetime) -> Optional[str]:
    if krx is None:
        return None
    end = now_kst.strftime("%Y%m%d")
    start = (now_kst - timedelta(days=15)).strftime("%Y%m%d")
    try:
        df = krx.get_market_ohlcv_by_date(start, end, "005930")
        if df is not None and not df.empty:
            return df.index[-1].strftime("%Y%m%d")
    except Exception as exc:
        print(f"[WARN] 최근 거래일 조회 실패: {exc}", file=sys.stderr)
    return None


def compute_forces_checks(ohlcv) -> List[Dict[str, str]]:
    """OHLCV 실데이터(~480일)로 주식단테 세력 판별 5가지 체크리스트 계산"""
    open_p = ohlcv["시가"].astype(float)
    high = ohlcv["고가"].astype(float)
    low = ohlcv["저가"].astype(float)
    close = ohlcv["종가"].astype(float)
    vol = ohlcv["거래량"].astype(float)

    last_close = float(close.iloc[-1])
    ema112 = float(close.ewm(span=112, adjust=False).mean().iloc[-1]) if len(close) >= 112 else None
    ema224 = float(close.ewm(span=224, adjust=False).mean().iloc[-1]) if len(close) >= 224 else None
    ema448 = float(close.ewm(span=448, adjust=False).mean().iloc[-1]) if len(close) >= 448 else None

    # 1) 밥그릇 단계 (1~4번 자리)
    trend80 = ((last_close / float(close.iloc[-80])) - 1.0) * 100.0 if len(close) >= 80 else 0.0
    if ema224 and ema224 > 0:
        gap224 = ((last_close / ema224) - 1.0) * 100.0
        if gap224 < -12.0 and trend80 < -5.0:
            bowl_status = "미충족"
            bowl_detail = f"1번 자리(투매·하락) 추정 · 224선 대비 {gap224:+.1f}% (80일 {trend80:+.1f}%)"
        elif gap224 < 3.0 and abs(trend80) <= 18.0:
            bowl_status = "관찰"
            bowl_detail = f"2번 자리(매집·횡보) 추정 · 224선 대비 {gap224:+.1f}% (80일 {trend80:+.1f}%)"
        elif -3.0 <= gap224 <= 18.0 and trend80 >= -3.0:
            bowl_status = "충족"
            bowl_detail = f"3번 자리(돌파·흔들기 핵심) 추정 · 224선 대비 {gap224:+.1f}% (80일 {trend80:+.1f}%)"
        elif gap224 > 18.0:
            bowl_status = "경고"
            bowl_detail = f"4번 자리(상승·분산 유의) 추정 · 224선 대비 {gap224:+.1f}% (80일 {trend80:+.1f}%)"
        else:
            bowl_status = "관찰"
            bowl_detail = f"전환 탐색 구간 · 224선 대비 {gap224:+.1f}% (80일 {trend80:+.1f}%)"
    else:
        gap224 = 0.0
        bowl_status = "관찰"
        bowl_detail = f"224일선 산출 데이터 부족 ({len(close)}일)"

    # 2) 매집봉 · 거래량(300%↑) — 최근 80거래일
    vol_ratio = vol / vol.shift(1).replace(0, np.nan)
    recent_80_idx = ohlcv.index[-80:] if len(ohlcv) >= 80 else ohlcv.index
    spike_300_cnt = int((vol_ratio.loc[recent_80_idx] >= 3.0).sum())

    body = (close - open_p).abs()
    upper_wick = high - np.maximum(open_p, close)
    wick_mask = (upper_wick >= body * 1.2) & (vol_ratio >= 2.0)
    wick_cnt = int(wick_mask.loc[recent_80_idx].sum())

    v5 = float(vol.tail(5).mean()) if len(vol) >= 5 else 0.0
    v20 = float(vol.tail(20).mean()) if len(vol) >= 20 else 0.0
    vol_cooling = (v20 > 0 and v5 <= v20 * 0.85)
    cool_txt = "눌림 거래량 감소" if vol_cooling else "거래량 유지/증가"

    if spike_300_cnt >= 3:
        vol_status = "충족"
    elif spike_300_cnt >= 1 or wick_cnt >= 2:
        vol_status = "관찰"
    else:
        vol_status = "미충족"
    vol_detail = f"최근 80일 내 300%↑ 급증 {spike_300_cnt}회 · 매집봉 후보 {wick_cnt}회 ({cool_txt})"

    # 3) 장기이평 (112·224·448일선)
    if ema112 and ema224 and ema448:
        spread = (max(ema112, ema224, ema448) - min(ema112, ema224, ema448)) / last_close * 100.0
        if ema112 > ema224 > ema448:
            arr = "정배열"
            ma_status = "충족" if last_close >= ema112 else "관찰"
        elif spread <= 8.0:
            arr = "수렴"
            ma_status = "충족" if last_close >= ema112 else "관찰"
        elif ema112 < ema224 < ema448:
            arr = "역배열"
            ma_status = "충족" if last_close >= ema112 else "미충족"
        else:
            arr = "혼조"
            ma_status = "관찰"
        ma_detail = (
            f"{arr} (이격폭 {spread:.1f}%) · "
            f"112선 {round_krw(ema112):,} / 224선 {round_krw(ema224):,} / 448선 {round_krw(ema448):,}"
        )
    else:
        ma_status = "관찰"
        ma_detail = f"장기이평 일부 데이터 부족 ({len(close)}일)"

    # 4) 공구리 · 개미털기(언더슈팅) — 최근 80거래일
    box_low = float(low.tail(80).min())
    box_high = float(high.tail(80).max())
    box_amp = ((box_high - box_low) / box_low * 100.0) if box_low > 0 else 0.0
    recent_low15 = float(low.tail(15).min())
    undershoot_recovered = (recent_low15 <= box_low * 1.03 and last_close > box_low * 1.05 and vol_cooling)

    if undershoot_recovered:
        box_status = "충족"
        box_detail = f"박스권 진폭 {box_amp:.1f}% · 하단 언더슈팅 후 저거래량 복귀"
    elif box_amp <= 28.0:
        box_status = "충족"
        box_detail = f"박스권 진폭 {box_amp:.1f}% · 비교적 안정적 공구리 다지기"
    elif box_amp <= 45.0:
        box_status = "관찰"
        box_detail = f"박스권 진폭 {box_amp:.1f}% · 변동성 보통"
    else:
        box_status = "경고"
        box_detail = f"박스권 진폭 {box_amp:.1f}% · 급등락 과대 구간"

    # 5) 설거지 경고 체크
    ret_daily = close.pct_change() * 100.0
    candle_rng = (high - low).replace(0, np.nan)
    wick_ratio = (upper_wick / candle_rng).fillna(0)
    heavy_vol = vol >= (vol.rolling(20).mean() * 2.5)
    sell_candle = heavy_vol & ((ret_daily <= -5.0) | (wick_ratio >= 0.55))
    recent20_sell = int(sell_candle.tail(20).sum())
    overheated = bool(ema224 and gap224 >= 30.0)

    if overheated and recent20_sell >= 1:
        wash_status = "경고"
        wash_detail = f"224선 대비 {gap224:+.1f}% 과열 + 최근 20일 대량거래 음봉/윗꼬리 {recent20_sell}회"
    elif recent20_sell >= 1:
        wash_status = "관찰"
        wash_detail = f"최근 20일 대량거래 음봉/긴 윗꼬리 {recent20_sell}회 (이격 {gap224:+.1f}%)"
    else:
        wash_status = "충족"
        wash_detail = f"설거지 장대음봉 없음 (224선 대비 {gap224:+.1f}%)"

    return [
        {"key": "bowl", "label": "밥그릇 단계 (1~4번 자리)", "status": bowl_status, "detail": bowl_detail},
        {"key": "volume", "label": "매집봉 · 거래량(300%↑)", "status": vol_status, "detail": vol_detail},
        {"key": "ema", "label": "장기이평 (112·224·448일선)", "status": ma_status, "detail": ma_detail},
        {"key": "box", "label": "공구리 · 개미털기(언더슈팅)", "status": box_status, "detail": box_detail},
        {"key": "wash", "label": "설거지 경고 체크", "status": wash_status, "detail": wash_detail},
    ]


def analyze_ticker_pykrx(meta: Dict[str, Any], end_date: str) -> Optional[Dict[str, Any]]:
    if krx is None:
        return None
    code = meta["code"]
    end_dt = datetime.strptime(end_date, "%Y%m%d")
    start_ohlcv = (end_dt - timedelta(days=760)).strftime("%Y%m%d")
    start_supply = (end_dt - timedelta(days=45)).strftime("%Y%m%d")

    ohlcv = krx.get_market_ohlcv_by_date(start_ohlcv, end_date, code)
    if ohlcv is None or len(ohlcv) < 25:
        print(f"[WARN] {code} ({meta['name']}): 일봉 데이터 부족", file=sys.stderr)
        return None

    ohlcv = ohlcv.sort_index()
    close = ohlcv["종가"].astype(float)
    high = ohlcv["고가"].astype(float)
    low = ohlcv["저가"].astype(float)
    vol = ohlcv["거래량"].astype(float)
    val = ohlcv["거래대금"].astype(float) if "거래대금" in ohlcv.columns else close * vol

    last_close = float(close.iloc[-1])
    prev_close = float(close.iloc[-2])
    ret20 = ((last_close / float(close.iloc[-21])) - 1.0) * 100.0 if len(close) >= 21 else 0.0
    avg_val_eok = float(val.tail(20).mean()) / 1e8

    ema112 = float(close.ewm(span=112, adjust=False).mean().iloc[-1]) if len(close) >= 112 else None
    ema224 = float(close.ewm(span=224, adjust=False).mean().iloc[-1]) if len(close) >= 224 else None
    ema448 = float(close.ewm(span=448, adjust=False).mean().iloc[-1]) if len(close) >= 448 else None

    forces_checks = compute_forces_checks(ohlcv)

    box20_low = float(low.tail(20).min())
    box60_high = float(high.tail(60).max())
    box120_high = float(high.tail(120).max())
    high_250 = float(high.tail(250).max())

    entry_low = round_krw(min(prev_close, last_close) * 0.985)
    entry_high = round_krw(last_close)
    stop_base = min(float(low.iloc[-1]), box20_low)
    if ema112 and ema112 < last_close and (last_close - ema112) / last_close < 0.10:
        stop_base = max(stop_base, ema112 * 0.985)
    stop_price = round_krw(stop_base * 0.995)

    t1 = round_krw(max(last_close * 1.05, box60_high * 0.99))
    t2 = round_krw(max(t1 * 1.06, (ema224 if ema224 and ema224 > last_close else box120_high)))
    t3 = round_krw(max(t2 * 1.06, high_250))

    stock_record: Dict[str, Any] = {
        "code": code,
        "name": meta["name"],
        "market": meta["market"],
        "sector": meta["sector"],
        "pattern": meta["pattern"],
        "tech": meta["tech"],
        "basePrice": int(round(last_close)),
        "ret20": round(ret20, 2),
        "entry": f"{entry_low:,} ~ {entry_high:,}원",
        "stop": f"{stop_price:,}원 (기준 저가/이평 이탈)",
        "target": f"{t1:,}원(1차) / {t2:,}원(2차) / {t3:,}원(3차)",
    }
    if avg_val_eok > 0:
        stock_record["avgVal"] = int(round(avg_val_eok))

    got_supply = False
    fx_buy = inst_buy = pension = trust = retail = 0.0
    try:
        inv = krx.get_market_trading_value_by_date(start_supply, end_date, code)
        if inv is not None and not inv.empty:
            inv20 = inv.tail(20)
            fx_buy = float(inv20["외국인합계"].sum()) / 1e8 if "외국인합계" in inv20.columns else 0.0
            inst_buy = float(inv20["기관합계"].sum()) / 1e8 if "기관합계" in inv20.columns else 0.0
            if "연기금" in inv20.columns:
                pension = float(inv20["연기금"].sum()) / 1e8
            elif "연기금 등" in inv20.columns:
                pension = float(inv20["연기금 등"].sum()) / 1e8
            trust = float(inv20["투신"].sum()) / 1e8 if "투신" in inv20.columns else 0.0
            retail = float(inv20["개인"].sum()) / 1e8 if "개인" in inv20.columns else 0.0
            if any(abs(v) > 0 for v in (fx_buy, inst_buy, pension, trust, retail)):
                got_supply = True
                stock_record.update({
                    "fxBuy": round(fx_buy, 1),
                    "instBuy": round(inst_buy, 1),
                    "pension": round(pension, 1),
                    "trust": round(trust, 1),
                    "retail": round(retail, 1),
                })
            else:
                print(f"[WARN] {code} 투자자 수급 모두 0 반환 → 기존 값 보존", file=sys.stderr)
        else:
            print(f"[WARN] {code} 투자자 수급 빈 DataFrame → 기존 값 보존", file=sys.stderr)
    except Exception as exc:
        print(f"[WARN] {code} 투자자 수급 조회 실패({exc}) → 기존 값 보존", file=sys.stderr)

    got_exh = False
    fx_ratio = 0.0
    fx_chg = 0.0
    try:
        exh = krx.get_exhaustion_rates_of_foreign_investment_by_date(start_supply, end_date, code)
        if exh is not None and not exh.empty and "지분율" in exh.columns:
            exh20 = exh.tail(20)
            fx_ratio = float(exh20["지분율"].iloc[-1])
            fx_chg = fx_ratio - float(exh20["지분율"].iloc[0])
            if fx_ratio > 0:
                got_exh = True
                stock_record["fxRatio"] = round(fx_ratio, 2)
                stock_record["fxChg"] = round(fx_chg, 2)
            else:
                print(f"[WARN] {code} 외인지분율 0 반환 → 기존 값 보존", file=sys.stderr)
        else:
            print(f"[WARN] {code} 외인지분율 빈 DataFrame → 기존 값 보존", file=sys.stderr)
    except Exception as exc:
        print(f"[WARN] {code} 외인지분율 조회 실패({exc}) → 기존 값 보존", file=sys.stderr)

    mcap_eok = 0
    try:
        cap = krx.get_market_cap_by_date(start_supply, end_date, code)
        if cap is not None and not cap.empty and "시가총액" in cap.columns:
            mcap_val = int(round(float(cap["시가총액"].iloc[-1]) / 1e8))
            if mcap_val > 0:
                mcap_eok = mcap_val
                stock_record["mcap"] = mcap_eok
            else:
                print(f"[WARN] {code} 시가총액 0 반환 → 기존 값 보존", file=sys.stderr)
        else:
            print(f"[WARN] {code} 시가총액 빈 DataFrame → 기존 값 보존", file=sys.stderr)
    except Exception as exc:
        print(f"[WARN] {code} 시가총액 조회 실패({exc}) → 기존 값 보존", file=sys.stderr)

    if got_supply and mcap_eok > 0:
        intensity = (fx_buy + inst_buy) / mcap_eok * 100.0
        stock_record["intensity"] = round(intensity, 3)

    ema_txt = (
        f"EMA112 {round_krw(ema112):,}원 / EMA224 {round_krw(ema224):,}원 / EMA448 {round_krw(ema448):,}원"
        if (ema112 and ema224 and ema448)
        else "장기 이평 일부 구간 데이터 수집 중"
    )

    analysis_record: Dict[str, Any] = {
        "verified": True,
        "entry": f"{entry_low:,} ~ {entry_high:,}원",
        "stop": f"{stop_price:,}원 (기준 저가/이평 이탈)",
        "t1": f"{t1:,}원 (단기 60일 고점 매물대)",
        "t2": f"{t2:,}원 (224일선/중기 저항)",
        "t3": f"{t3:,}원 (250일 고점 영역)",
        "srNote": (
            f"{end_date[:4]}-{end_date[4:6]}-{end_date[6:8]} 실제 종가 {int(round(last_close)):,}원 기준 · "
            f"{ema_txt}"
        ),
        "forcesChecks": forces_checks,
    }

    if got_supply:
        exh_txt = f" 외인지분 {fx_ratio:.2f}%({fx_chg:+.2f}%p)." if got_exh else ""
        analysis_record["supplySummary"] = (
            f"20영업일 누적: 외인({fx_buy:+.1f}억)·기관({inst_buy:+.1f}억)·연기금({pension:+.1f}억)·"
            f"투신({trust:+.1f}억) vs 개인({retail:+.1f}억).{exh_txt}"
        )

    return {"stock": stock_record, "analysis": analysis_record}


def build_today_event(
    today_key: str,
    market_news: List[Dict[str, str]],
    latest_videos: Dict[str, List[Dict[str, str]]],
    existing_event: Dict[str, Any],
    top_codes: List[str],
) -> Optional[Dict[str, Any]]:
    if not market_news and not latest_videos.get("sampro") and not latest_videos.get("dante"):
        return existing_event if existing_event else None

    mm_dd = f"{today_key[5:7]}/{today_key[8:10]}"
    ev = dict(existing_event or {})
    ev["badge"] = f"{mm_dd} 자동 갱신"

    if market_news:
        ev["title"] = market_news[0]["title"]
        ev["summary"] = " · ".join(f"[{n['sentiment']}] {n['title']}" for n in market_news[:3])
        ev["newsItems"] = market_news[:3]

    sampro_list = latest_videos.get("sampro", [])
    if sampro_list:
        v0 = sampro_list[0]
        ev["sampro"] = f"삼프로TV({v0.get('dateLabel', mm_dd)}) 최신 영상: {v0['title']} (영상: {v0['url']} )"

    dante_list = latest_videos.get("dante", [])
    if dante_list:
        d0 = dante_list[0]
        ev["dante"] = f"주식단테({d0.get('dateLabel', mm_dd)}) 최신 영상: {d0['title']} (영상: {d0['url']} )"

    if not ev.get("stocks"):
        ev["stocks"] = top_codes
    return ev


def main() -> int:
    now_kst = datetime.now(KST)
    today_key = now_kst.strftime("%Y-%m-%d")

    existing = load_existing()
    prev_stocks: Dict[str, Any] = existing.get("stocks", {}) if isinstance(existing, dict) else {}
    prev_analysis: Dict[str, Any] = existing.get("analysis", {}) if isinstance(existing, dict) else {}
    prev_events: Dict[str, Any] = existing.get("events", {}) if isinstance(existing, dict) else {}
    prev_videos: Dict[str, Any] = existing.get("latestVideos", {}) if isinstance(existing, dict) else {}

    final_stocks: Dict[str, Any] = {k: dict(v) for k, v in prev_stocks.items() if isinstance(v, dict)}
    final_analysis: Dict[str, Any] = {k: dict(v) for k, v in prev_analysis.items() if isinstance(v, dict)}
    final_events: Dict[str, Any] = {k: dict(v) for k, v in prev_events.items() if isinstance(v, dict)}

    # 1. pykrx 일봉·수급 갱신 (주말/실패 시 기존 값 보존)
    last_biz = get_last_business_date(now_kst)
    if last_biz:
        updated_pykrx = 0
        for meta in TARGET_TICKERS:
            code = meta["code"]
            try:
                res = analyze_ticker_pykrx(meta, last_biz)
            except Exception as exc:
                print(f"[WARN] {code} pykrx 예외: {exc}", file=sys.stderr)
                res = None
            if res is not None:
                merged_st = dict(final_stocks.get(code, {}))
                merged_st.update(res["stock"])
                final_stocks[code] = merged_st

                merged_an = dict(final_analysis.get(code, {}))
                merged_an.update(res["analysis"])
                final_analysis[code] = merged_an
                updated_pykrx += 1

        if updated_pykrx > 0 and all(float(s.get("intensity", 0.0) or 0.0) != 0.0 for s in final_stocks.values()):
            ranked = sorted(final_stocks.values(), key=lambda s: float(s.get("intensity", 0.0)), reverse=True)
            for idx, rec in enumerate(ranked, start=1):
                rec["rank"] = idx
        print(f"[OK] pykrx 갱신 완료: {updated_pykrx}종목 (기준일 {last_biz})")
    else:
        print("[INFO] 최근 거래일 확인 불가(휴장/네트워크 오류) — 기존 수급·가격 보존, 뉴스·유튜브만 갱신")

    # 2. YouTube 공개 RSS 최신 영상 수집 (주말/휴장일에도 항상 시도)
    latest_videos = fetch_latest_youtube_videos(now_kst, prev_videos)

    # 3. Google News RSS 당일 증시 뉴스 수집
    market_news = fetch_google_news("코스피 코스닥 증시 마감 when:2d", max_items=3)
    if market_news:
        print(f"[OK] 시장 뉴스 RSS: {len(market_news)}건 수집")
    else:
        print("[WARN] 시장 뉴스 RSS: 조회 실패 또는 결과 없음", file=sys.stderr)
    time.sleep(0.35)

    # 4. 종목별 뉴스 + 최신 영상 키워드 매칭
    news_hit_count = 0
    for meta in TARGET_TICKERS:
        code = meta["code"]
        name = meta["name"]
        st_rec = dict(final_stocks.get(code, {}))
        an_rec = dict(final_analysis.get(code, {}))

        # YouTube 키워드 매칭 (매칭된 경우에만 업데이트, 없으면 기존 코멘트 보존)
        matched_sampro = match_latest_video_for_stock(latest_videos.get("sampro", []), meta["keywords"])
        if matched_sampro:
            st_rec["samproView"] = f"최신 영상({matched_sampro.get('dateLabel', '')}): {matched_sampro['title']}"
            st_rec["samproLatestUrl"] = matched_sampro["url"]

        matched_dante = match_latest_video_for_stock(latest_videos.get("dante", []), meta["keywords"])
        if matched_dante:
            st_rec["danteView"] = f"최신 영상({matched_dante.get('dateLabel', '')}): {matched_dante['title']}"
            st_rec["danteLatestUrl"] = matched_dante["url"]

        # Google News RSS (when:7d)
        stock_news = fetch_google_news(f"{name} 주식 when:7d", max_items=3)
        if stock_news:
            news_hit_count += 1
            top = stock_news[0]
            date_prefix = f"{top['dateLabel']} " if top.get("dateLabel") else ""
            st_rec["newsTag"] = f"{date_prefix}{top['title']}"[:90]
            an_rec["upcomingNews"] = " · ".join(
                f"({n.get('dateLabel', '')}) {n['title']}" for n in stock_news[:2]
            )
            an_rec["marketMood"] = (
                f"최근 뉴스 키워드 자동 분류({top['sentiment']}): {top['title']}"
            )
            an_rec["impact"] = top["sentiment"]
            an_rec["newsItems"] = stock_news

        if st_rec:
            final_stocks[code] = st_rec
        if an_rec:
            final_analysis[code] = an_rec
        time.sleep(0.35)

    print(f"[OK] 종목별 뉴스 RSS 수집 완료: {news_hit_count}/{len(TARGET_TICKERS)}종목")

    # 5. 오늘(KST) 일정 자동 생성/업데이트
    top_codes = [m["code"] for m in TARGET_TICKERS[:6]]
    today_ev = build_today_event(
        today_key=today_key,
        market_news=market_news,
        latest_videos=latest_videos,
        existing_event=final_events.get(today_key, {}),
        top_codes=top_codes,
    )
    if today_ev:
        final_events[today_key] = today_ev

    broadcast_updated_at = compute_broadcast_updated_at(latest_videos, today_key)
    as_of_label = (
        f"{last_biz[:4]}-{last_biz[4:6]}-{last_biz[6:8]} (일봉 기준)"
        if last_biz
        else str(existing.get("asOfDate", "2026.11.16~12.11 실데이터"))
    )

    payload: Dict[str, Any] = {
        "asOfDate": as_of_label,
        "todayDate": today_key,
        "updatedAt": now_kst.strftime("%Y-%m-%d %H:%M KST"),
        "broadcastUpdatedAt": broadcast_updated_at,
        "latestVideos": latest_videos,
        "stocks": final_stocks,
        "analysis": final_analysis,
        "events": final_events,
    }

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT_PATH.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print(f"[OK] {OUTPUT_PATH} 저장 완료 ({today_key}, 방송 반영 {broadcast_updated_at})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
