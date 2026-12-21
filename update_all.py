#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
주식 캘린더 & 단테 스크리너 v2 — 한국투자증권(KIS) Open API 실전 연동 엔진
- KIS REST API 실전 도메인: https://openapi.koreainvestment.com:9443
- OAuth 토큰 캐싱: data/.kis_token.json (1분 1회 제한 방어, ~23시간 재사용)
- 현재가(FHKST01010100), 일별 투자자 확정 수급(FHKST01010900),
  장중 외국인/기관 추정가집계(HHPTJ04160200), 기간별 일봉(FHKST03010100)
- YouTube RSS 3채널: 삼프로TV, 주식단테, 이진우의 손에 잡히는 경제(손경제유니버스 공식)
- 100점 만점 종합 스코어링 (수급 30 / 뉴스·일정 20 / 영상 모멘텀 15 / 단테 기법 35)
  → 총점 70점 이상 & 제외 경고 없음: 진입 가능(타점 추천) / 미만 또는 경고: 관망
- 미확인(null) 항목은 가짜 점수로 채우지 않고 0점/미확인 표시 + 유효 가중치 기준 병기
- 가짜/목데이터 생성 금지: 실패 시 기존 정상 데이터 보존 및 sourceStatus 명시
"""

from __future__ import annotations

import hashlib
import html as html_lib
import json
import os
import re
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

# ---------------------------------------------------------------------------
# 기본 경로 및 상수
# ---------------------------------------------------------------------------
ROOT_DIR = Path(__file__).resolve().parent
DATA_DIR = ROOT_DIR / "data"
TOKEN_CACHE_PATH = DATA_DIR / ".kis_token.json"
SUPPLY_HISTORY_PATH = DATA_DIR / "supply_history.json"
LATEST_DATA_PATH = DATA_DIR / "latest_data.json"
AI_CACHE_PATH = DATA_DIR / "ai_cache.json"
SCORE_HISTORY_PATH = DATA_DIR / "score_history.json"

KST = timezone(timedelta(hours=9))
KIS_BASE_URL = "https://openapi.koreainvestment.com:9443"

TOKEN_REUSE_SECONDS = 23 * 3600
TOKEN_MIN_COOLDOWN_SECONDS = 65

# 100점 만점 배점 기준
WEIGHT_SUPPLY = 30
WEIGHT_NEWS = 20
WEIGHT_YOUTUBE = 15
WEIGHT_TECH = 35
RECOMMEND_THRESHOLD = 70

# 기본 추적 12종목 (코드, 종목명, 시장, 영상/뉴스 매칭 키워드)
WATCHLIST: List[Dict[str, Any]] = [
    {"code": "290550", "name": "디케이티", "market": "KOSDAQ", "keywords": ["디케이티", "DKT", "FPCA", "BBU"]},
    {"code": "121600", "name": "나노신소재", "market": "KOSDAQ", "keywords": ["나노신소재", "CNT", "도전재", "2차전지"]},
    {"code": "322000", "name": "HD현대에너지솔루션", "market": "KOSPI", "keywords": ["HD현대에너지솔루션", "현대에너지솔루션", "태양광", "모듈"]},
    {"code": "096530", "name": "씨젠", "market": "KOSDAQ", "keywords": ["씨젠", "진단키트", "PCR", "분자진단"]},
    {"code": "328130", "name": "루닛", "market": "KOSDAQ", "keywords": ["루닛", "의료AI", "루닛인사이트", "루닛스코프"]},
    {"code": "352820", "name": "하이브", "market": "KOSPI", "keywords": ["하이브", "HYBE", "방탄소년단", "BTS", "위버스", "엔터"]},
    {"code": "373220", "name": "LG에너지솔루션", "market": "KOSPI", "keywords": ["LG에너지솔루션", "LG엔솔", "배터리", "ESS", "2차전지"]},
    {"code": "003670", "name": "포스코퓨처엠", "market": "KOSPI", "keywords": ["포스코퓨처엠", "양극재", "음극재", "2차전지"]},
    {"code": "068270", "name": "셀트리온", "market": "KOSPI", "keywords": ["셀트리온", "바이오시밀러", "짐펜트라", "FDA"]},
    {"code": "066570", "name": "LG전자", "market": "KOSPI", "keywords": ["LG전자", "가전", "전장", "냉난방공조", "HVAC"]},
    {"code": "036810", "name": "에프에스티", "market": "KOSDAQ", "keywords": ["에프에스티", "FST", "펠리클", "EUV", "칠러"]},
    {"code": "247540", "name": "에코프로비엠", "market": "KOSDAQ", "keywords": ["에코프로비엠", "에코프로", "양극재", "2차전지"]},
]

PRESS_WHITELIST = [
    "한국경제", "한경", "매일경제", "매경", "서울경제", "서경",
    "머니투데이", "이데일리", "연합뉴스", "연합인포맥스", "뉴스1", "뉴시스",
    "파이낸셜뉴스", "아시아경제", "조선비즈", "헤럴드경제", "디지털타임스",
    "전자신문", "블로터", "딜사이트", "더벨", "인포스탁데일리", "MTN",
    "이투데이", "SBS Biz", "한국경제TV",
]

FUTURE_KEYWORDS = [
    "예정", "출시", "승인", "임상", "발표", "수주", "컨퍼런스",
    "개최", "공급", "양산", "실적발표", "실적 발표", "허가", "계약",
    "착공", "가동", "공개", "설명회", "IR", "주총", "학회",
]

POSITIVE_NEWS_KEYWORDS = [
    "수주", "계약", "공급", "승인", "허가", "출시", "양산", "흑자",
    "호실적", "성장", "돌파", "신고가", "확대", "투자", "매출 증가",
    "영업이익 증가", "상향", "MOU", "임상 성공", "FDA", "최대",
]

NEGATIVE_NEWS_KEYWORDS = [
    "적자", "감소", "하향", "연기", "취소", "실패", "악재", "경고",
    "제재", "과징금", "소송", "패소", "리콜", "지연", "부진", "차질",
]

CRITICAL_RISK_KEYWORDS = [
    "유상증자", "횡령", "배임", "거래정지", "상장폐지", "감자",
    "영업정지", "압수수색", "분식회계", "워크아웃", "부도", "회생절차",
]

# YouTube RSS 3채널 (삼프로TV, 주식단테, 이진우의 손에 잡히는 경제)
YOUTUBE_CHANNELS = [
    {"name": "삼프로TV", "shortName": "삼프로", "channelId": "UChlv4GSd7OQl3js-jkLOnFA"},
    {"name": "주식단테", "shortName": "단테", "channelId": "UC6ij59Gy_HnqO4pFu9A_zgQ"},
    {"name": "이진우의 손에 잡히는 경제", "shortName": "손경제", "channelId": "UCiYbaVEODktcsh09454Grow"},
]

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


# ---------------------------------------------------------------------------
# 유틸리티 함수
# ---------------------------------------------------------------------------
def load_dotenv_local() -> None:
    env_path = ROOT_DIR / ".env"
    if not env_path.exists():
        return
    try:
        for raw in env_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v
    except Exception:
        pass


def now_kst() -> datetime:
    return datetime.now(tz=KST)


def fmt_kst(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S KST")


def safe_int(val: Any, default: int = 0) -> int:
    if val is None:
        return default
    s = str(val).replace(",", "").strip()
    if s in ("", "-", "+"):
        return default
    try:
        return int(float(s))
    except ValueError:
        return default


def safe_float(val: Any, default: float = 0.0) -> float:
    if val is None:
        return default
    s = str(val).replace(",", "").strip()
    if s in ("", "-", "+"):
        return default
    try:
        return float(s)
    except ValueError:
        return default


def read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def write_json_atomic(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    tmp_path.replace(path)


def detect_market_session(dt: datetime) -> str:
    if dt.weekday() >= 5:
        return "휴장"
    hm = dt.hour * 100 + dt.minute
    if 900 <= hm < 1530:
        return "장중"
    return "장마감"


def merge_non_empty(existing: Any, incoming: Any) -> Any:
    if incoming is None:
        return existing
    if isinstance(incoming, str) and incoming.strip() == "":
        return existing
    if isinstance(incoming, list) and len(incoming) == 0 and isinstance(existing, list) and len(existing) > 0:
        return existing
    if isinstance(incoming, dict) and isinstance(existing, dict):
        if len(incoming) == 0:
            return existing
        merged = dict(existing)
        for k, v in incoming.items():
            if k in merged:
                merged[k] = merge_non_empty(merged[k], v)
            else:
                merged[k] = v
        return merged
    return incoming


# ---------------------------------------------------------------------------
# 한국투자증권(KIS) Open API 클라이언트
# ---------------------------------------------------------------------------
class KISClient:
    def __init__(self, app_key: str, app_secret: str) -> None:
        self.app_key = app_key.strip()
        self.app_secret = app_secret.strip()
        self.session = requests.Session()
        self.access_token: Optional[str] = None
        self.last_call_ts: float = 0.0

    def _throttle(self, min_interval: float = 0.14) -> None:
        elapsed = time.time() - self.last_call_ts
        if elapsed < min_interval:
            time.sleep(min_interval - elapsed)
        self.last_call_ts = time.time()

    def ensure_token(self) -> str:
        now_ts = time.time()
        cached = read_json(TOKEN_CACHE_PATH, {})
        if isinstance(cached, dict):
            token = cached.get("access_token")
            issued_epoch = safe_float(cached.get("issued_at_epoch"), 0.0)
            expires_epoch = safe_float(cached.get("expires_at_epoch"), 0.0)
            key_hint = cached.get("key_hint", "")
            current_hint = self.app_key[-4:] if len(self.app_key) >= 4 else ""

            if token and key_hint == current_hint:
                effective_expiry = expires_epoch if expires_epoch > 0 else (issued_epoch + TOKEN_REUSE_SECONDS)
                if now_ts < min(issued_epoch + TOKEN_REUSE_SECONDS, effective_expiry - 1800):
                    self.access_token = token
                    return token

            last_attempt = safe_float(cached.get("last_attempt_epoch"), issued_epoch)
            if last_attempt > 0 and (now_ts - last_attempt) < TOKEN_MIN_COOLDOWN_SECONDS:
                wait_sec = TOKEN_MIN_COOLDOWN_SECONDS - (now_ts - last_attempt)
                if 0 < wait_sec <= 70:
                    print(f"[KIS] 토큰 발급 1분 제한 방어 대기: {wait_sec:.1f}초")
                    time.sleep(wait_sec)

        url = f"{KIS_BASE_URL}/oauth2/tokenP"
        body = {
            "grant_type": "client_credentials",
            "appkey": self.app_key,
            "appsecret": self.app_secret,
        }
        headers = {"content-type": "application/json; charset=utf-8"}

        prev_cache = cached if isinstance(cached, dict) else {}
        prev_cache["last_attempt_epoch"] = time.time()
        write_json_atomic(TOKEN_CACHE_PATH, prev_cache)

        resp = self.session.post(url, headers=headers, json=body, timeout=15)
        if resp.status_code != 200:
            raise RuntimeError(f"KIS 토큰 발급 실패 HTTP {resp.status_code}: {resp.text[:250]}")

        data = resp.json()
        token = data.get("access_token")
        if not token:
            raise RuntimeError(f"KIS 토큰 응답에 access_token 없음: {str(data)[:250]}")

        expires_in = safe_int(data.get("expires_in"), 86400)
        issued_at = time.time()
        token_record = {
            "access_token": token,
            "token_type": data.get("token_type", "Bearer"),
            "issued_at_epoch": issued_at,
            "expires_at_epoch": issued_at + expires_in,
            "issued_at_kst": fmt_kst(now_kst()),
            "last_attempt_epoch": issued_at,
            "key_hint": self.app_key[-4:] if len(self.app_key) >= 4 else "",
        }
        write_json_atomic(TOKEN_CACHE_PATH, token_record)
        self.access_token = token
        print("[KIS] 새 접근토큰 발급 및 캐시 저장 완료")
        return token

    def _headers(self, tr_id: str) -> Dict[str, str]:
        if not self.access_token:
            self.ensure_token()
        return {
            "content-type": "application/json; charset=utf-8",
            "authorization": f"Bearer {self.access_token}",
            "appkey": self.app_key,
            "appsecret": self.app_secret,
            "tr_id": tr_id,
            "custtype": "P",
        }

    def _get(self, path: str, tr_id: str, params: Dict[str, str], retries: int = 2) -> Dict[str, Any]:
        url = f"{KIS_BASE_URL}{path}"
        last_err: Optional[Exception] = None
        for attempt in range(retries + 1):
            try:
                self._throttle()
                resp = self.session.get(url, headers=self._headers(tr_id), params=params, timeout=15)
                if resp.status_code == 429 or resp.status_code >= 500:
                    time.sleep(0.8 * (attempt + 1))
                    continue
                if resp.status_code != 200:
                    raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
                data = resp.json()
                rt_cd = str(data.get("rt_cd", ""))
                if rt_cd not in ("0", ""):
                    msg_cd = data.get("msg_cd", "")
                    msg1 = data.get("msg1", "")
                    if msg_cd in ("EGW00123", "EGW00121") and attempt == 0:
                        if TOKEN_CACHE_PATH.exists():
                            c = read_json(TOKEN_CACHE_PATH, {})
                            c["issued_at_epoch"] = 0
                            write_json_atomic(TOKEN_CACHE_PATH, c)
                        self.access_token = None
                        self.ensure_token()
                        continue
                    raise RuntimeError(f"KIS {tr_id} 오류({msg_cd}): {msg1}")
                return data
            except Exception as exc:
                last_err = exc
                if attempt < retries:
                    time.sleep(0.6 * (attempt + 1))
        raise RuntimeError(f"KIS {tr_id} 호출 실패: {last_err}")

    def inquire_price(self, code: str) -> Dict[str, Any]:
        data = self._get(
            "/uapi/domestic-stock/v1/quotations/inquire-price",
            "FHKST01010100",
            {"FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": code},
        )
        return data.get("output") or {}

    def inquire_investor(self, code: str) -> List[Dict[str, Any]]:
        data = self._get(
            "/uapi/domestic-stock/v1/quotations/inquire-investor",
            "FHKST01010900",
            {"FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": code},
        )
        out = data.get("output")
        return out if isinstance(out, list) else []

    def inquire_investor_estimate(self, code: str) -> Optional[Dict[str, Any]]:
        data = self._get(
            "/uapi/domestic-stock/v1/quotations/investor-trend-estimate",
            "HHPTJ04160200",
            {"MKSC_SHRN_ISCD": code},
        )
        rows = data.get("output2")
        if not isinstance(rows, list) or not rows:
            return None
        for row in rows:
            frgn = row.get("frgn_fake_ntby_qty")
            orgn = row.get("orgn_fake_ntby_qty")
            if frgn not in (None, "") or orgn not in (None, ""):
                return {
                    "bsopHourGb": str(row.get("bsop_hour_gb", "")),
                    "foreign": safe_int(frgn, 0),
                    "inst": safe_int(orgn, 0),
                    "totalFi": safe_int(row.get("sum_fake_ntby_qty"), safe_int(frgn, 0) + safe_int(orgn, 0)),
                    "source": "KIS:HHPTJ04160200",
                }
        return None

    def inquire_daily_chart(self, code: str, total_calendar_days: int = 760) -> List[Dict[str, Any]]:
        end_dt = now_kst().date()
        start_limit = end_dt - timedelta(days=total_calendar_days)
        by_date: Dict[str, Dict[str, Any]] = {}
        cur_end = end_dt
        for _ in range(8):
            cur_start = max(start_limit, cur_end - timedelta(days=110))
            data = self._get(
                "/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice",
                "FHKST03010100",
                {
                    "FID_COND_MRKT_DIV_CODE": "J",
                    "FID_INPUT_ISCD": code,
                    "FID_INPUT_DATE_1": cur_start.strftime("%Y%m%d"),
                    "FID_INPUT_DATE_2": cur_end.strftime("%Y%m%d"),
                    "FID_PERIOD_DIV_CODE": "D",
                    "FID_ORG_ADJ_PRC": "0",
                },
            )
            rows = data.get("output2")
            if not isinstance(rows, list) or not rows:
                break
            oldest_in_page: Optional[str] = None
            for r in rows:
                d = str(r.get("stck_bsop_date", "")).strip()
                if len(d) != 8:
                    continue
                close_p = safe_int(r.get("stck_clpr"), 0)
                if close_p <= 0:
                    continue
                by_date[d] = {
                    "date": d,
                    "open": safe_int(r.get("stck_oprc"), close_p),
                    "high": safe_int(r.get("stck_hgpr"), close_p),
                    "low": safe_int(r.get("stck_lwpr"), close_p),
                    "close": close_p,
                    "volume": safe_int(r.get("acml_vol"), 0),
                    "tradingValue": safe_int(r.get("acml_tr_pbmn"), 0),
                }
                if oldest_in_page is None or d < oldest_in_page:
                    oldest_in_page = d
            if not oldest_in_page or cur_start <= start_limit:
                break
            oldest_dt = datetime.strptime(oldest_in_page, "%Y%m%d").date()
            next_end = oldest_dt - timedelta(days=1)
            if next_end >= cur_end:
                break
            cur_end = next_end
            if len(by_date) >= 480:
                break
        return [by_date[d] for d in sorted(by_date.keys())]


# ---------------------------------------------------------------------------
# 수급 누적 (20거래일 롤링) & 연속 매수일 계산
# ---------------------------------------------------------------------------
def update_supply_history_for_stock(
    history_map: Dict[str, Dict[str, Any]],
    code: str,
    confirmed_rows: List[Dict[str, Any]],
    estimate_row: Optional[Dict[str, Any]],
    today_ymd: str,
    market_session: str,
    now_str: str,
) -> Dict[str, Any]:
    stock_hist = dict(history_map.get(code, {}))
    has_today_confirmed = False

    for row in confirmed_rows:
        d = str(row.get("stck_bsop_date", "")).strip()
        if len(d) != 8:
            continue
        frgn = safe_int(row.get("frgn_ntby_qty"), 0)
        orgn = safe_int(row.get("orgn_ntby_qty"), 0)
        prsn = safe_int(row.get("prsn_ntby_qty"), 0)
        frgn_amt = safe_int(row.get("frgn_ntby_tr_pbmn"), 0)
        orgn_amt = safe_int(row.get("orgn_ntby_tr_pbmn"), 0)
        prsn_amt = safe_int(row.get("prsn_ntby_tr_pbmn"), 0)

        all_zero = (frgn == 0 and orgn == 0 and prsn == 0 and frgn_amt == 0 and orgn_amt == 0)
        existing = stock_hist.get(d)

        if d == today_ymd and market_session == "장중":
            continue
        if all_zero and existing and (existing.get("foreign", 0) != 0 or existing.get("inst", 0) != 0):
            continue
        if not all_zero or not existing:
            stock_hist[d] = {
                "date": d,
                "foreign": frgn,
                "inst": orgn,
                "indiv": prsn,
                "foreignAmt": frgn_amt,
                "instAmt": orgn_amt,
                "indivAmt": prsn_amt,
                "status": "확정",
                "isProvisional": False,
                "source": "KIS:FHKST01010900",
                "updatedAt": now_str,
            }
            if d == today_ymd and not all_zero:
                has_today_confirmed = True

    if estimate_row and not has_today_confirmed:
        est_frgn = safe_int(estimate_row.get("foreign"), 0)
        est_orgn = safe_int(estimate_row.get("inst"), 0)
        existing_today = stock_hist.get(today_ymd)
        est_is_zero = (est_frgn == 0 and est_orgn == 0)
        if existing_today and existing_today.get("status") == "확정":
            pass
        elif est_is_zero and existing_today and (existing_today.get("foreign", 0) != 0 or existing_today.get("inst", 0) != 0):
            pass
        elif market_session == "장중" or not existing_today:
            stock_hist[today_ymd] = {
                "date": today_ymd,
                "foreign": est_frgn,
                "inst": est_orgn,
                "indiv": -(est_frgn + est_orgn),
                "foreignAmt": 0,
                "instAmt": 0,
                "indivAmt": 0,
                "status": "잠정",
                "isProvisional": True,
                "bsopHourGb": estimate_row.get("bsopHourGb", ""),
                "source": estimate_row.get("source", "KIS:HHPTJ04160200"),
                "updatedAt": now_str,
            }

    sorted_dates = sorted(stock_hist.keys())
    if len(sorted_dates) > 60:
        for old_d in sorted_dates[:-60]:
            del stock_hist[old_d]

    history_map[code] = stock_hist

    recent_dates = sorted(stock_hist.keys())[-20:]
    rows_20 = [stock_hist[d] for d in recent_dates]

    foreign_20 = sum(safe_int(r.get("foreign"), 0) for r in rows_20)
    inst_20 = sum(safe_int(r.get("inst"), 0) for r in rows_20)
    indiv_20 = sum(safe_int(r.get("indiv"), 0) for r in rows_20)
    fi_20 = foreign_20 + inst_20

    foreign_pos_days = sum(1 for r in rows_20 if safe_int(r.get("foreign"), 0) > 0)
    inst_pos_days = sum(1 for r in rows_20 if safe_int(r.get("inst"), 0) > 0)
    fi_pos_days = sum(
        1 for r in rows_20 if (safe_int(r.get("foreign"), 0) + safe_int(r.get("inst"), 0)) > 0
    )

    # 최근 연속 비개인(외+기) 순매수 일수
    consec_fi_buy = 0
    for r in reversed(rows_20):
        if (safe_int(r.get("foreign"), 0) + safe_int(r.get("inst"), 0)) > 0:
            consec_fi_buy += 1
        else:
            break

    latest_row = rows_20[-1] if rows_20 else {}
    prev_row = rows_20[-2] if len(rows_20) >= 2 else {}
    latest_is_prov = bool(latest_row.get("isProvisional", False))
    supply_status = "잠정" if latest_is_prov else ("확정" if rows_20 else "대기")

    today_fi = safe_int(latest_row.get("foreign"), 0) + safe_int(latest_row.get("inst"), 0)
    prev_fi = safe_int(prev_row.get("foreign"), 0) + safe_int(prev_row.get("inst"), 0)

    return {
        "status": supply_status,
        "isProvisional": latest_is_prov,
        "latestDate": latest_row.get("date", ""),
        "daysCount": len(rows_20),
        "foreign20d": foreign_20,
        "inst20d": inst_20,
        "indiv20d": indiv_20,
        "fi20d": fi_20,
        "foreignPosDays": foreign_pos_days,
        "instPosDays": inst_pos_days,
        "fiPosDays": fi_pos_days,
        "consecutiveFiBuyDays": consec_fi_buy,
        "today": {
            "foreign": safe_int(latest_row.get("foreign"), 0),
            "inst": safe_int(latest_row.get("inst"), 0),
            "indiv": safe_int(latest_row.get("indiv"), 0),
            "fi": today_fi,
            "status": latest_row.get("status", supply_status),
            "isProvisional": latest_is_prov,
        },
        "prevDelta": {
            "foreign": safe_int(latest_row.get("foreign"), 0) - safe_int(prev_row.get("foreign"), 0),
            "inst": safe_int(latest_row.get("inst"), 0) - safe_int(prev_row.get("inst"), 0),
            "fi": today_fi - prev_fi,
        },
        "history20d": [
            {
                "date": r.get("date", ""),
                "foreign": safe_int(r.get("foreign"), 0),
                "inst": safe_int(r.get("inst"), 0),
                "indiv": safe_int(r.get("indiv"), 0),
                "fi": safe_int(r.get("foreign"), 0) + safe_int(r.get("inst"), 0),
                "status": r.get("status", "확정"),
                "isProvisional": bool(r.get("isProvisional", False)),
            }
            for r in rows_20
        ],
    }


# ---------------------------------------------------------------------------
# 단테 기법 기술적 분석 + 매물대 기반 3단계 목표가 + 해설 자동 생성
# ---------------------------------------------------------------------------
def calc_ema_series(closes: List[float], period: int) -> List[float]:
    if not closes:
        return []
    k = 2.0 / (period + 1.0)
    ema = [closes[0]]
    for price in closes[1:]:
        ema.append(price * k + ema[-1] * (1.0 - k))
    return ema


def round_tick_krx(price: float) -> int:
    p = max(1, int(round(price)))
    if p < 2000:
        unit = 1
    elif p < 5000:
        unit = 5
    elif p < 20000:
        unit = 10
    elif p < 50000:
        unit = 50
    elif p < 200000:
        unit = 100
    elif p < 500000:
        unit = 500
    else:
        unit = 1000
    return int(round(p / unit) * unit)


def detect_volume_profile_resistance(candles: List[Dict[str, Any]], current_price: float) -> List[int]:
    """최근 120거래일 거래량 가중 매물대 상위 저항 가격대 2~3개 추출."""
    if not candles or current_price <= 0:
        return []
    sample = candles[-120:]
    lows = [c["low"] for c in sample]
    highs = [c["high"] for c in sample]
    lo_all, hi_all = min(lows), max(highs)
    if hi_all <= lo_all:
        return []
    bins = 12
    step = (hi_all - lo_all) / bins
    vol_bins = [0.0] * bins
    for c in sample:
        typical = (c["high"] + c["low"] + c["close"]) / 3.0
        idx = min(bins - 1, max(0, int((typical - lo_all) / step)))
        vol_bins[idx] += float(c["volume"])
    # 현재가보다 높은 매물대 구간을 거래량 순으로 정렬
    upper = []
    for idx, v in enumerate(vol_bins):
        mid_p = lo_all + step * (idx + 0.5)
        if mid_p > current_price * 1.03:
            upper.append((v, round_tick_krx(mid_p)))
    upper.sort(key=lambda x: x[0], reverse=True)
    # 중복 근접 구간 제거 후 오름차순 반환
    picked: List[int] = []
    for _, price in upper:
        if all(abs(price - p) / max(1, p) >= 0.04 for p in picked):
            picked.append(price)
        if len(picked) >= 3:
            break
    picked.sort()
    return picked


def analyze_technicals(
    candles: List[Dict[str, Any]],
    price_info: Dict[str, Any],
    supply_summary: Dict[str, Any],
    stock_events: List[Dict[str, Any]],
) -> Dict[str, Any]:
    closes = [float(c["close"]) for c in candles]
    vols = [float(c["volume"]) for c in candles]
    highs = [float(c["high"]) for c in candles]
    lows = [float(c["low"]) for c in candles]

    current_price = safe_int(price_info.get("stck_prpr"), int(closes[-1]) if closes else 0)
    change_pct = safe_float(price_info.get("prdy_ctrt"), 0.0)

    ema20 = calc_ema_series(closes, 20)[-1] if closes else 0.0
    ema60 = calc_ema_series(closes, 60)[-1] if closes else 0.0
    ema112 = calc_ema_series(closes, 112)[-1] if len(closes) >= 20 else 0.0
    ema224 = calc_ema_series(closes, 224)[-1] if len(closes) >= 40 else 0.0
    ema448 = calc_ema_series(closes, 448)[-1] if len(closes) >= 60 else 0.0

    # 300%↑ 매집봉 탐지 (최근 60거래일 이내)
    accumulation_bars: List[Dict[str, Any]] = []
    if len(candles) >= 25:
        start_idx = max(20, len(candles) - 60)
        for i in range(start_idx, len(candles)):
            prev_vols = vols[i - 20 : i]
            avg_v = sum(prev_vols) / len(prev_vols) if prev_vols else 0.0
            if avg_v > 0 and vols[i] >= avg_v * 3.0:
                c = candles[i]
                body_top = max(c["open"], c["close"])
                rng = max(1.0, c["high"] - c["low"])
                upper_wick_ratio = (c["high"] - body_top) / rng
                accumulation_bars.append({
                    "date": c["date"],
                    "volRatio": round(vols[i] / avg_v, 2),
                    "upperWickRatio": round(upper_wick_ratio, 2),
                    "close": c["close"],
                })
    has_accum_300 = len(accumulation_bars) > 0
    latest_accum = accumulation_bars[-1] if accumulation_bars else None

    # 기준봉 탐지 (최근 90거래일 내 직전 20봉 평균 대비 거래량 200%↑ & 양봉 몸통 3%↑)
    # 300%↑ 돌파/매집봉 우선, 동일 조건이면 가장 최근 봉 선택
    reference_bar: Optional[Dict[str, Any]] = None
    ref_candidates: List[Dict[str, Any]] = []
    if len(candles) >= 25:
        start_ref = max(20, len(candles) - 90)
        for i in range(start_ref, len(candles)):
            c = candles[i]
            prev_avg_v = sum(vols[i - 20 : i]) / 20.0
            if prev_avg_v <= 0 or c["open"] <= 0:
                continue
            vol_ratio = vols[i] / prev_avg_v
            body_pct = (c["close"] - c["open"]) / c["open"] * 100.0
            if vol_ratio >= 2.0 and body_pct >= 3.0 and c["close"] > c["open"]:
                label = "300%↑ 돌파·매집 기준봉" if vol_ratio >= 3.0 else "200%↑ 거래량 급증 기준봉"
                ref_candidates.append({
                    "date": c["date"],
                    "mmdd": f"{c['date'][4:6]}/{c['date'][6:8]}",
                    "open": int(c["open"]),
                    "low": int(c["low"]),
                    "high": int(c["high"]),
                    "close": int(c["close"]),
                    "volRatio": round(vol_ratio, 2),
                    "bodyPct": round(body_pct, 2),
                    "label": label,
                    "isStrong300": vol_ratio >= 3.0,
                })
    if ref_candidates:
        strong_refs = [r for r in ref_candidates if r["isStrong300"]]
        reference_bar = strong_refs[-1] if strong_refs else ref_candidates[-1]

    # 대량거래 장대음봉 탐지 (최근 5거래일 내 거래량 2.5배↑ & 음봉 -6% 이상)
    heavy_bear_bar = False
    heavy_bear_detail = ""
    if len(candles) >= 25:
        for i in range(max(20, len(candles) - 5), len(candles)):
            c = candles[i]
            prev_avg_v = sum(vols[i - 20 : i]) / 20.0
            body_pct = ((c["close"] - c["open"]) / c["open"] * 100.0) if c["open"] > 0 else 0.0
            if prev_avg_v > 0 and c["volume"] >= prev_avg_v * 2.5 and body_pct <= -6.0:
                heavy_bear_bar = True
                heavy_bear_detail = f"{c['date'][4:6]}/{c['date'][6:8]} 거래량 {c['volume']/prev_avg_v:.1f}배·음봉 {body_pct:.1f}%"
                break

    # 공구리(바닥 박스 지지/저항 압축)
    gongguri = False
    box_low = min(lows[-60:]) if len(lows) >= 20 else (min(lows) if lows else float(current_price))
    box_high = max(highs[-60:]) if len(highs) >= 20 else (max(highs) if highs else float(current_price))
    if len(candles) >= 30 and box_low > 0:
        box_span_pct = (box_high - box_low) / box_low * 100.0
        touches = sum(1 for lo in lows[-60:] if lo <= box_low * 1.05)
        if box_span_pct <= 45.0 and touches >= 4:
            gongguri = True
    else:
        box_span_pct = 0.0

    # 설거지 경고 탐지: 고점권(최근 120일 상단 85%+)에서 대량거래 장대음봉 or 윗꼬리 과다 + 수급 이탈
    high_120 = max(highs[-120:]) if len(highs) >= 20 else box_high
    near_top = high_120 > 0 and current_price >= high_120 * 0.85
    fi20 = safe_int(supply_summary.get("fi20d"), 0)
    today_fi = safe_int(supply_summary.get("today", {}).get("fi"), 0)
    seolgeoji_warning = False
    if (heavy_bear_bar and (near_top or fi20 < 0)) or (
        latest_accum and near_top and latest_accum.get("upperWickRatio", 0) >= 0.55 and today_fi < 0 and fi20 < 0
    ):
        seolgeoji_warning = True

    # 중대 악재 뉴스 키워드 확인
    critical_news_hits = []
    for ev in stock_events:
        title = str(ev.get("title", ""))
        hits = [kw for kw in CRITICAL_RISK_KEYWORDS if kw in title]
        if hits:
            critical_news_hits.extend(hits)
    critical_news_hits = list(dict.fromkeys(critical_news_hits))

    # 제외 조건 (빨간불)
    exclude_reasons: List[str] = []
    temp_stop = str(price_info.get("temp_stop_yn", "N")).upper() == "Y"
    if temp_stop:
        exclude_reasons.append("거래정지")
    mrkt_warn = str(price_info.get("mrkt_warn_cls_code", "00")).strip()
    if mrkt_warn in ("01", "02", "03"):
        warn_map = {"01": "투자주의", "02": "투자경고", "03": "투자위험"}
        exclude_reasons.append(warn_map[mrkt_warn])
    if seolgeoji_warning:
        exclude_reasons.append("설거지 경고(고점권 대량매도/수급 이탈)")
    if heavy_bear_bar and not seolgeoji_warning:
        exclude_reasons.append(f"대량거래 장대음봉({heavy_bear_detail})")
    if critical_news_hits:
        exclude_reasons.append(f"중대 악재({', '.join(critical_news_hits[:2])})")
    if change_pct <= -12.0:
        exclude_reasons.append(f"당일 급락({change_pct:.1f}%)")
    if len(closes) >= 6 and closes[-6] > 0:
        chg_5d = (closes[-1] - closes[-6]) / closes[-6] * 100.0
        if chg_5d <= -25.0:
            exclude_reasons.append(f"5일 급락({chg_5d:.1f}%)")
    else:
        chg_5d = 0.0
    if ema448 > 0 and current_price > 0 and current_price < ema448 * 0.72 and fi20 < 0:
        exclude_reasons.append("EMA448 크게 하회 + 수급 이탈")

    excluded = len(exclude_reasons) > 0

    # 역매공파 → 오돌이 3단계 배지 + 단테 기법 현재 위치
    above_112 = ema112 > 0 and current_price >= ema112 * 0.99
    above_224 = ema224 > 0 and current_price >= ema224 * 0.99
    above_448 = ema448 > 0 and current_price >= ema448 * 0.99
    near_112_224 = (
        (ema112 > 0 and abs(current_price - ema112) / ema112 <= 0.05)
        or (ema224 > 0 and abs(current_price - ema224) / ema224 <= 0.05)
    )
    supply_ok = fi20 > 0 or safe_int(supply_summary.get("fiPosDays"), 0) >= 10

    if seolgeoji_warning:
        dante_position = "세력(설거지 경고)"
    elif above_112 and above_224 and (has_accum_300 or supply_ok) and not excluded:
        dante_position = "오돌이(돌파·눌림 타점)"
    elif gongguri and has_accum_300:
        dante_position = "세력(매집봉·공구리)"
    elif has_accum_300:
        dante_position = "세력(매집봉 출현)"
    elif gongguri:
        dante_position = "세력(공구리 바닥)"
    else:
        dante_position = "역매공파(초기 탐색)"

    if above_112 and above_224 and (has_accum_300 or supply_ok) and not excluded:
        stage = "타점"
        stage_level = 3
        stage_reason = "EMA112·224 상단 안착 + 매집/수급 동반 (오돌이 돌파·눌림 구간)"
    elif (gongguri or near_112_224) and (has_accum_300 or above_112) and not excluded:
        stage = "대기"
        stage_level = 2
        stage_reason = "매집봉 이후 공구리/장기이평(112·224) 수렴 대기 구간"
    else:
        stage = "관찰"
        stage_level = 1
        stage_reason = "장기이평 하회 또는 초기 바닥 탐색 구간" if not excluded else f"제외 경고: {exclude_reasons[0]}"

    # 자동 해설 문구 (한국어)
    if seolgeoji_warning:
        dante_comment = (
            "최근 고점권 또는 수급 이탈 구간에서 대량거래 음봉·윗꼬리가 포착되어 "
            "세력 물량 소화(설거지) 가능성이 있습니다. 추격 매수를 피하고 바닥 재형성까지 관망하세요."
        )
    elif dante_position == "오돌이(돌파·눌림 타점)":
        dante_comment = (
            "역매공파 과정을 거쳐 장기이평(EMA112·224) 위로 안착한 오돌이 구간입니다. "
            "급등 추격보다는 EMA112·224 부근 눌림 지지 여부와 거래량 감소 후 재양봉 출현 시점을 분할 타점으로 보세요."
        )
    elif dante_position == "세력(매집봉·공구리)":
        dante_comment = (
            "300%↑ 매집봉이 먼저 출현한 뒤 바닥 박스권(공구리)에서 변동성을 압축 중입니다. "
            "공구리 하단 손절 기준을 짧게 잡고, EMA112 돌파 시 거래량이 동반되는지 확인하는 대기 전략이 유리합니다."
        )
    elif gongguri:
        dante_comment = (
            f"최근 60거래일 변동폭({box_span_pct:.1f}%) 내에서 하단 지지가 반복되는 공구리 구간입니다. "
            "아직 대량 매집봉이 뚜렷하지 않다면 박스 상단 돌파 및 수급 유입을 먼저 확인하세요."
        )
    elif has_accum_300:
        dante_comment = (
            f"최근 {len(accumulation_bars)}회의 300%↑ 매집봉이 포착되었습니다. "
            "매집 이후 가격이 EMA112·224 아래로 무너지지 않고 공구리를 다지는지 확인한 뒤 접근하세요."
        )
    else:
        dante_comment = (
            "아직 장기이평(EMA112·224) 하단의 역매공파 초기 탐색 구간입니다. "
            "성급한 진입보다는 대량 매집봉 출현과 바닥 공구리 형성을 확인한 뒤 관찰에서 대기로 상향하세요."
        )

    if reference_bar:
        dante_comment += (
            f" 손절 기준은 최근 {reference_bar['label']}인 기준봉({reference_bar['mmdd']}, "
            f"거래량 {reference_bar['volRatio']:.1f}배·몸통 +{reference_bar['bodyPct']:.1f}%)의 "
            f"시가 {int(reference_bar['open']):,}원 이탈 여부입니다(저가 {int(reference_bar['low']):,}원 참고)."
        )
    else:
        dante_comment += (
            " 최근 90거래일 내 뚜렷한 기준봉(거래량 200%↑·양봉 3%↑)이 확인되지 않아 "
            "손절가는 기준봉 확인필요(최근 60일 박스 하단 저가 참고) 상태로 표시합니다."
        )

    # 매물대 기반 가격 전략: 매수가 / 손절가 / 1차·2차·3차 목표가
    base_p = float(current_price if current_price > 0 else (closes[-1] if closes else 0))
    res_levels = detect_volume_profile_resistance(candles, base_p)
    if base_p > 0:
        if ema112 > 0 and base_p * 0.88 <= ema112 <= base_p * 1.015:
            buy_p = round_tick_krx(ema112)
            buy_basis = "EMA112 지지선 부근"
        elif gongguri and box_low > base_p * 0.82:
            buy_p = round_tick_krx(max(box_low * 1.03, base_p * 0.96))
            buy_basis = "공구리 박스 하단~중단 눌림"
        else:
            buy_p = round_tick_krx(base_p * 0.98)
            buy_basis = "현재가 대비 -2% 눌림 분할"

        if reference_bar and reference_bar.get("open", 0) > 0:
            stop_p = int(reference_bar["open"])
            stop_basis = (
                f"기준봉({reference_bar['mmdd']}) 시가 이탈 "
                f"(시가 {stop_p:,}원 / 저가 {int(reference_bar['low']):,}원 참고)"
            )
            stop_source = "reference_bar"
        elif box_low > 0:
            stop_p = round_tick_krx(box_low)
            stop_basis = f"기준봉 확인필요 · 최근 60일 박스 하단 저가({stop_p:,}원) 참고"
            stop_source = "box_low_fallback"
        else:
            stop_p = 0
            stop_basis = "기준봉 확인필요"
            stop_source = "unknown"

        t1 = res_levels[0] if len(res_levels) >= 1 else round_tick_krx(max(buy_p * 1.10, box_high if box_high > buy_p * 1.05 else buy_p * 1.10))
        t2 = res_levels[1] if len(res_levels) >= 2 else round_tick_krx(max(t1 * 1.10, ema448 if ema448 > t1 * 1.03 else t1 * 1.10))
        t3 = res_levels[2] if len(res_levels) >= 3 else round_tick_krx(max(t2 * 1.12, high_120 * 1.05 if high_120 > t2 else t2 * 1.12))

        if t2 <= t1:
            t2 = round_tick_krx(t1 * 1.10)
        if t3 <= t2:
            t3 = round_tick_krx(t2 * 1.12)

        strategy = {
            "buyPrice": buy_p,
            "buyBasis": buy_basis,
            "buy1": buy_p,
            "buy2": round_tick_krx(min(buy_p * 0.95, ema224 if (ema224 > 0 and ema224 > buy_p * 0.80) else buy_p * 0.95)),
            "stopPrice": stop_p,
            "stopBasis": stop_basis,
            "stopSource": stop_source,
            "stop": stop_p,
            "referenceBar": reference_bar,
            "target1": t1,
            "target1Basis": "1차 매물대/박스 상단",
            "target2": t2,
            "target2Basis": "2차 매물대/장기이평(EMA448)",
            "target3": t3,
            "target3Basis": "3차 매물대/전고점 돌파",
            "volumeProfileLevels": res_levels,
        }
    else:
        strategy = {
            "buyPrice": 0, "buyBasis": "데이터 미확인", "buy1": 0, "buy2": 0,
            "stopPrice": 0, "stopBasis": "기준봉 확인필요", "stopSource": "unknown", "stop": 0, "referenceBar": None,
            "target1": 0, "target1Basis": "-", "target2": 0, "target2Basis": "-",
            "target3": 0, "target3Basis": "-", "volumeProfileLevels": [],
        }

    return {
        "ema20": round(ema20, 1),
        "ema60": round(ema60, 1),
        "ema112": round(ema112, 1),
        "ema224": round(ema224, 1),
        "ema448": round(ema448, 1),
        "above112": above_112,
        "above224": above_224,
        "above448": above_448,
        "referenceBar": reference_bar,
        "hasAccum300": has_accum_300,
        "accumCount": len(accumulation_bars),
        "latestAccum": latest_accum,
        "heavyBearBar": heavy_bear_bar,
        "heavyBearDetail": heavy_bear_detail,
        "seolgeojiWarning": seolgeoji_warning,
        "criticalNewsHits": critical_news_hits,
        "gongguri": gongguri,
        "boxLow": int(round(box_low)),
        "boxHigh": int(round(box_high)),
        "boxSpanPct": round(box_span_pct, 1),
        "chg5d": round(chg_5d, 2),
        "stage": stage,
        "stageLevel": stage_level,
        "stageReason": stage_reason,
        "dantePosition": dante_position,
        "danteComment": dante_comment,
        "excluded": excluded,
        "excludeReasons": exclude_reasons,
        "candlesCount": len(candles),
        "strategy": strategy,
    }


# ---------------------------------------------------------------------------
# 100점 만점 종합 스코어링 (수급 30 / 뉴스·일정 20 / 영상 15 / 단테 기법 35)
# ---------------------------------------------------------------------------
def compute_composite_score(
    supply: Dict[str, Any],
    tech: Dict[str, Any],
    stock_events: List[Dict[str, Any]],
    matched_videos: List[Dict[str, Any]],
    news_ok: bool,
    youtube_ok: bool,
) -> Dict[str, Any]:
    """
    미확인/실패 항목은 가짜 점수를 채우지 않고 0점 및 available=False로 표기하며,
    유효 가중치 기준 환산 점수(effectiveScorePct)도 함께 반환합니다.
    """
    # 1) 수급 (30점)
    sup_days = safe_int(supply.get("daysCount"), 0)
    if sup_days > 0:
        sup_avail = True
        fi20 = safe_int(supply.get("fi20d"), 0)
        fi_pos_days = safe_int(supply.get("fiPosDays"), 0)
        consec = safe_int(supply.get("consecutiveFiBuyDays"), 0)
        today_fi = safe_int(supply.get("today", {}).get("fi"), 0)

        s_cum = 12.0 if fi20 > 0 else (4.0 if fi20 == 0 else 0.0)
        s_days = min(10.0, (fi_pos_days / max(1, sup_days)) * 12.0)
        s_consec = min(4.0, consec * 1.2)
        s_today = 4.0 if today_fi > 0 else 0.0
        sup_score = round(min(WEIGHT_SUPPLY, s_cum + s_days + s_consec + s_today), 1)
        sup_note = f"20일 외+기 {fi20:+,}주 / 양수일 {fi_pos_days}/{sup_days}일 / 연속 {consec}일 ({supply.get('status','대기')})"
    else:
        sup_avail = False
        sup_score = 0.0
        sup_note = "미확인 (수급 데이터 수집 대기)"

    # 2) 뉴스·일정 이슈 (20점)
    if stock_events:
        news_avail = True
        pos_cnt = sum(1 for e in stock_events if e.get("impact") == "호재")
        neg_cnt = sum(1 for e in stock_events if e.get("impact") == "악재")
        dart_cnt = sum(1 for e in stock_events if e.get("type") == "dart")
        ai_cnt = sum(1 for e in stock_events if e.get("aiEvaluated"))
        ai_bonus = 0.0
        if ai_cnt > 0:
            for e in stock_events:
                if e.get("aiEvaluated"):
                    st_val = safe_float(e.get("aiStrength"), 3.0)
                    if e.get("impact") == "호재":
                        ai_bonus += (st_val - 2.0) * 0.9
                    elif e.get("impact") == "악재":
                        ai_bonus -= (st_val - 1.5) * 1.1
            ai_bonus = max(-6.0, min(6.0, ai_bonus))
        base_n = 8.0 + min(8.0, pos_cnt * 3.0) + min(4.0, dart_cnt * 2.0) - min(12.0, neg_cnt * 4.0) + ai_bonus
        news_score = round(max(0.0, min(WEIGHT_NEWS, base_n)), 1)
        news_note = f"관련 {len(stock_events)}건 (호재 {pos_cnt} / 악재 {neg_cnt} / 공시 {dart_cnt}" + (f" · AI {ai_cnt}건)" if ai_cnt else ")")
    elif news_ok:
        news_avail = True
        news_score = 6.0
        news_note = "특이 악재/호재 뉴스 없음 (중립 기본 6점)"
    else:
        news_avail = False
        news_score = 0.0
        news_note = "미확인 (뉴스 RSS 응답 없음)"

    # 3) 영상 모멘텀 (15점) — 삼프로TV · 이진우의 손에 잡히는 경제 · 주식단테
    if matched_videos:
        yt_avail = True
        ch_set = {v.get("channelShort") or v.get("channel") for v in matched_videos}
        yt_score = round(min(WEIGHT_YOUTUBE, len(matched_videos) * 4.0 + len(ch_set) * 2.5), 1)
        yt_note = f"3채널 언급 {len(matched_videos)}건 ({', '.join(sorted(ch_set))})"
    elif youtube_ok:
        yt_avail = True
        yt_score = 0.0
        yt_note = "최근 3채널 영상 내 직접 언급 없음"
    else:
        yt_avail = False
        yt_score = 0.0
        yt_note = "미확인 (YouTube RSS 응답 없음)"

    # 4) 단테 기법 차트 (35점)
    if safe_int(tech.get("candlesCount"), 0) > 0:
        tech_avail = True
        t_pts = 0.0
        if tech.get("above112"):
            t_pts += 7.0
        if tech.get("above224"):
            t_pts += 7.0
        if tech.get("above448"):
            t_pts += 4.0
        if tech.get("hasAccum300"):
            t_pts += 9.0
        if tech.get("gongguri"):
            t_pts += 6.0
        if tech.get("stage") == "타점":
            t_pts += 2.0
        if tech.get("heavyBearBar"):
            t_pts -= 12.0
        if tech.get("seolgeojiWarning"):
            t_pts -= 18.0
        tech_score = round(max(0.0, min(WEIGHT_TECH, t_pts)), 1)
        tech_note = f"{tech.get('dantePosition','관찰')} (일봉 {tech.get('candlesCount')}개 기준)"
    else:
        tech_avail = False
        tech_score = 0.0
        tech_note = "미확인 (일봉 차트 데이터 없음)"

    total_score = round(sup_score + news_score + yt_score + tech_score, 1)
    effective_weight = (
        (WEIGHT_SUPPLY if sup_avail else 0)
        + (WEIGHT_NEWS if news_avail else 0)
        + (WEIGHT_YOUTUBE if yt_avail else 0)
        + (WEIGHT_TECH if tech_avail else 0)
    )
    effective_pct = round((total_score / effective_weight) * 100.0, 1) if effective_weight > 0 else 0.0

    excluded = bool(tech.get("excluded", False))
    buyable = (total_score >= RECOMMEND_THRESHOLD) and (not excluded)
    verdict = "진입 가능(타점 추천)" if buyable else "관망"
    if excluded:
        verdict_reason = f"제외 경고 발생: {', '.join(tech.get('excludeReasons', []))}"
    elif buyable:
        verdict_reason = f"총점 {total_score:.1f}점(기준 {RECOMMEND_THRESHOLD}점↑) 및 제외 경고 없음"
    else:
        verdict_reason = f"총점 {total_score:.1f}점으로 추천 기준({RECOMMEND_THRESHOLD}점) 미달"

    return {
        "total": total_score,
        "max": 100,
        "effectiveWeight": effective_weight,
        "effectiveScorePct": effective_pct,
        "buyable": buyable,
        "verdict": verdict,
        "verdictReason": verdict_reason,
        "threshold": RECOMMEND_THRESHOLD,
        "breakdown": {
            "supply": {"score": sup_score, "max": WEIGHT_SUPPLY, "available": sup_avail, "note": sup_note},
            "news": {"score": news_score, "max": WEIGHT_NEWS, "available": news_avail, "note": news_note},
            "youtube": {"score": yt_score, "max": WEIGHT_YOUTUBE, "available": yt_avail, "note": yt_note},
            "technical": {"score": tech_score, "max": WEIGHT_TECH, "available": tech_avail, "note": tech_note},
        },
    }


# ---------------------------------------------------------------------------
# Google News RSS (화이트리스트 + 미래형 키워드 + 호재/악재/방향 분류)
# ---------------------------------------------------------------------------
def classify_event_impact(title: str) -> Tuple[str, str, str]:
    pos_hits = [k for k in POSITIVE_NEWS_KEYWORDS if k in title]
    neg_hits = [k for k in NEGATIVE_NEWS_KEYWORDS + CRITICAL_RISK_KEYWORDS if k in title]
    if len(pos_hits) > len(neg_hits):
        return "호재", "상방 우호", f"긍정 키워드({', '.join(pos_hits[:2])}) 포함 — 수급·거래량 동반 시 우호적 반응 가능"
    if len(neg_hits) > len(pos_hits):
        return "악재", "하방 경계", f"부정/주의 키워드({', '.join(neg_hits[:2])}) 포함 — 단기 변동성 확대 및 하단 지지 확인 필요"
    return "중립", "관망/확인", "방향성 중립 키워드 — 실제 발표 수치·계약 규모 및 시장 반응 확인 권장"


def extract_candidate_date(text: str, ref_dt: datetime) -> str:
    m = re.search(r"(20\d{2})\s*년\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일", text)
    if m:
        try:
            return datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)), tzinfo=KST).strftime("%Y-%m-%d")
        except ValueError:
            pass
    m2 = re.search(r"(\d{1,2})\s*월\s*(\d{1,2})\s*일", text)
    if m2:
        try:
            mo, da = int(m2.group(1)), int(m2.group(2))
            if 1 <= mo <= 12 and 1 <= da <= 31:
                yr = ref_dt.year if mo >= ref_dt.month - 1 else ref_dt.year + 1
                return datetime(yr, mo, da, tzinfo=KST).strftime("%Y-%m-%d")
        except ValueError:
            pass
    m3 = re.search(r"(\d{1,2})\s*월(?:\s*(초|중순|말|경))?", text)
    if m3:
        mo = int(m3.group(1))
        if 1 <= mo <= 12:
            yr = ref_dt.year if mo >= ref_dt.month else ref_dt.year + 1
            da = {"초": 5, "중순": 15, "말": 25, "경": 15}.get(m3.group(2) or "", 15)
            try:
                return datetime(yr, mo, da, tzinfo=KST).strftime("%Y-%m-%d")
            except ValueError:
                pass
    return ref_dt.strftime("%Y-%m-%d")


def fetch_google_news_events(watchlist: List[Dict[str, Any]], ref_dt: datetime) -> Tuple[List[Dict[str, Any]], bool, str]:
    events: List[Dict[str, Any]] = []
    seen_titles = set()
    ok_count = 0
    err_msgs: List[str] = []
    headers = {"User-Agent": USER_AGENT}

    for item in watchlist:
        code = item["code"]
        name = item["name"]
        query = f'"{name}" (예정 OR 출시 OR 승인 OR 임상 OR 발표 OR 수주 OR 컨퍼런스 OR 유상증자 OR 적자)'
        url = (
            "https://news.google.com/rss/search?q="
            + urllib.parse.quote(query)
            + "&hl=ko&gl=KR&ceid=KR:ko"
        )
        try:
            resp = requests.get(url, headers=headers, timeout=12)
            resp.raise_for_status()
            ok_count += 1
            root = ET.fromstring(resp.content)
            for node in root.findall("./channel/item")[:10]:
                title = (node.findtext("title") or "").strip()
                link = (node.findtext("link") or "").strip()
                pub_date = (node.findtext("pubDate") or "").strip()
                source_el = node.find("source")
                source_name = (source_el.text or "").strip() if source_el is not None else ""

                if not any(w in source_name or w in title for w in PRESS_WHITELIST):
                    continue
                matched_kw = [kw for kw in FUTURE_KEYWORDS + CRITICAL_RISK_KEYWORDS if kw in title]
                if not matched_kw:
                    continue
                if title in seen_titles:
                    continue
                seen_titles.add(title)

                clean_title = re.sub(r"\s*-\s*[^-]+$", "", title).strip()
                ev_date = extract_candidate_date(clean_title, ref_dt)
                impact, direction, impact_basis = classify_event_impact(clean_title)
                ev_id = f"news-{code}-{abs(hash(clean_title)) % 10**9}"
                events.append({
                    "id": ev_id,
                    "date": ev_date,
                    "code": code,
                    "name": name,
                    "title": clean_title,
                    "source": source_name or "언론사",
                    "url": link,
                    "pubDate": pub_date,
                    "keywords": matched_kw[:3],
                    "impact": impact,
                    "direction": direction,
                    "impactBasis": impact_basis,
                    "type": "news",
                    "status": "후보",
                })
        except Exception as exc:
            err_msgs.append(f"{name}:{exc}")
        time.sleep(0.15)

    events.sort(key=lambda x: (x.get("date", ""), x.get("name", "")))
    if ok_count == 0:
        return [], False, f"뉴스 RSS 전체 실패 ({'; '.join(err_msgs[:2])})"
    return events[:100], True, f"성공 ({ok_count}/{len(watchlist)}종목, 후보 {len(events)}건)"


# ---------------------------------------------------------------------------
# YouTube RSS 3채널 (삼프로TV, 주식단테, 이진우의 손에 잡히는 경제)
# ---------------------------------------------------------------------------
def fetch_youtube_videos() -> Tuple[List[Dict[str, Any]], bool, str]:
    videos: List[Dict[str, Any]] = []
    ok_channels: List[str] = []
    ns = {
        "atom": "http://www.w3.org/2005/Atom",
        "yt": "http://www.youtube.com/xml/schemas/2015",
        "media": "http://search.yahoo.com/mrss/",
    }
    headers = {"User-Agent": USER_AGENT}

    for ch in YOUTUBE_CHANNELS:
        url = f"https://www.youtube.com/feeds/videos.xml?channel_id={ch['channelId']}"
        try:
            resp = requests.get(url, headers=headers, timeout=12)
            resp.raise_for_status()
            ok_channels.append(ch["shortName"])
            root = ET.fromstring(resp.content)
            for entry in root.findall("atom:entry", ns)[:12]:
                title = (entry.findtext("atom:title", "", ns) or "").strip()
                published = (entry.findtext("atom:published", "", ns) or "").strip()
                video_id = (entry.findtext("yt:videoId", "", ns) or "").strip()
                desc = (entry.findtext("media:group/media:description", "", ns) or "").strip()
                link_el = entry.find("atom:link", ns)
                href = link_el.attrib.get("href", "") if link_el is not None else ""
                if not href and video_id:
                    href = f"https://www.youtube.com/watch?v={video_id}"
                videos.append({
                    "channel": ch["name"],
                    "channelShort": ch["shortName"],
                    "channelId": ch["channelId"],
                    "videoId": video_id,
                    "title": title,
                    "description": desc[:400],
                    "url": href,
                    "published": published,
                })
        except Exception as exc:
            print(f"[YouTube] {ch['name']} RSS 실패: {exc}")

    videos.sort(key=lambda x: x.get("published", ""), reverse=True)
    if not ok_channels:
        return [], False, "YouTube RSS 3채널 조회 실패"
    return videos[:36], True, f"성공 ({len(ok_channels)}/3채널: {', '.join(ok_channels)}, {len(videos)}건)"


def match_videos_for_stock(item: Dict[str, Any], videos: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    kws = list(dict.fromkeys([item["name"], item["code"]] + list(item.get("keywords", []))))
    matched: List[Dict[str, Any]] = []
    for v in videos:
        haystack = f"{v.get('title', '')} {v.get('description', '')}".lower()
        hits = [kw for kw in kws if kw and kw.lower() in haystack]
        if hits:
            matched.append({
                "channel": v.get("channel"),
                "channelShort": v.get("channelShort"),
                "title": v.get("title"),
                "url": v.get("url"),
                "published": v.get("published"),
                "matchedKeywords": hits[:3],
            })
    return matched[:6]


# ---------------------------------------------------------------------------
# DART 공시 (선택)
# ---------------------------------------------------------------------------
def fetch_dart_disclosures(dart_key: str, ref_dt: datetime) -> Tuple[List[Dict[str, Any]], bool, str]:
    if not dart_key:
        return [], False, "선택 사항 (DART_API_KEY 미설정)"
    bgn_de = (ref_dt - timedelta(days=7)).strftime("%Y%m%d")
    end_de = ref_dt.strftime("%Y%m%d")
    names = {w["name"]: w["code"] for w in WATCHLIST}
    url = "https://opendart.fss.or.kr/api/list.json"
    params = {
        "crtfc_key": dart_key,
        "bgn_de": bgn_de,
        "end_de": end_de,
        "page_no": "1",
        "page_count": "100",
    }
    try:
        resp = requests.get(url, params=params, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        if data.get("status") != "000":
            return [], False, f"DART 응답: {data.get('message', '오류')}"
        matched: List[Dict[str, Any]] = []
        for r in data.get("list", []):
            corp = str(r.get("corp_name", "")).strip()
            if corp in names:
                rd = str(r.get("rcept_dt", ""))
                date_fmt = f"{rd[:4]}-{rd[4:6]}-{rd[6:8]}" if len(rd) == 8 else ref_dt.strftime("%Y-%m-%d")
                rcept_no = str(r.get("rcept_no", ""))
                report_nm = str(r.get("report_nm", "")).strip()
                impact, direction, impact_basis = classify_event_impact(report_nm)
                matched.append({
                    "id": f"dart-{rcept_no}",
                    "date": date_fmt,
                    "code": names[corp],
                    "name": corp,
                    "title": report_nm,
                    "source": "DART",
                    "url": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcept_no}",
                    "pubDate": date_fmt,
                    "keywords": ["공시"],
                    "impact": impact,
                    "direction": direction,
                    "impactBasis": impact_basis,
                    "type": "dart",
                    "status": "후보",
                })
        return matched[:30], True, f"성공 (최근 7일 공시 {len(matched)}건)"
    except Exception as exc:
        return [], False, f"DART 오류: {exc}"



# ---------------------------------------------------------------------------
# v3 기능 1: 공시·뉴스 Gemini AI 재료 정밀 채점 (data/ai_cache.json 중복 방지)
# ---------------------------------------------------------------------------
GEMINI_MODEL = "gemini-2.5-flash"
MAX_AI_CALLS_PER_RUN = 12


def event_cache_key(ev: Dict[str, Any]) -> str:
    raw = f"{ev.get('url', '')}|{ev.get('title', '')}".encode("utf-8", errors="ignore")
    return hashlib.sha256(raw).hexdigest()[:24]


def apply_ai_to_event(ev: Dict[str, Any], ai_res: Dict[str, Any]) -> None:
    sentiment = str(ai_res.get("sentiment", ev.get("impact", "중립"))).strip()
    if sentiment not in ("호재", "악재", "중립"):
        sentiment = "중립"
    strength = max(1, min(5, safe_int(ai_res.get("strength"), 3)))
    horizon = str(ai_res.get("horizon", "단기")).strip()
    if horizon not in ("단기", "중장기"):
        horizon = "단기"
    theme = str(ai_res.get("theme", "")).strip()
    summary = str(ai_res.get("summary", "")).strip()

    ev["impact"] = sentiment
    ev["direction"] = "상방 우호" if sentiment == "호재" else ("하방 경계" if sentiment == "악재" else "관망/확인")
    ev["aiEvaluated"] = True
    ev["aiStrength"] = strength
    ev["aiHorizon"] = horizon
    ev["aiTheme"] = theme
    ev["aiSummary"] = summary
    if summary:
        ev["impactBasis"] = f"[AI {strength}/5·{horizon}] {summary}"


def call_gemini_for_event(ev: Dict[str, Any], api_key: str) -> Optional[Dict[str, Any]]:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
    prompt = (
        "다음 한국 주식 뉴스/공시 제목을 분석해 JSON 객체 하나만 반환하세요.\n"
        "필수 키: code, sentiment('호재'|'악재'|'중립'), strength(1~5 정수), "
        "horizon('단기'|'중장기'), theme(짧은 테마명), summary(한국어 1문장 근거).\n"
        f"종목코드: {ev.get('code', '')}\n"
        f"종목명: {ev.get('name', '')}\n"
        f"언론사/출처: {ev.get('source', '')}\n"
        f"제목: {ev.get('title', '')}"
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json",
        },
    }
    resp = requests.post(url, params={"key": api_key}, json=payload, timeout=18)
    if resp.status_code != 200:
        raise RuntimeError(f"Gemini HTTP {resp.status_code}: {resp.text[:160]}")
    data = resp.json()
    text = (
        data.get("candidates", [{}])[0]
        .get("content", {})
        .get("parts", [{}])[0]
        .get("text", "")
        .strip()
    )
    if not text:
        return None
    # 방어적 코드블록 제거
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text).strip()
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        return None
    parsed["code"] = ev.get("code", "")
    return parsed


def enrich_events_with_gemini(
    events: List[Dict[str, Any]],
    gemini_key: str,
    ai_cache: Dict[str, Any],
    now_str: str,
) -> Dict[str, Any]:
    cache_hits = 0
    for ev in events:
        ck = event_cache_key(ev)
        cached = ai_cache.get(ck)
        if isinstance(cached, dict) and cached.get("sentiment"):
            apply_ai_to_event(ev, cached)
            cache_hits += 1

    if not gemini_key:
        return {
            "ok": False,
            "mode": "keyword_fallback",
            "message": "AI 채점: 미설정(키워드 기본)" + (f" · 캐시 {cache_hits}건 적용" if cache_hits else ""),
            "newAnalyzed": 0,
            "cacheHits": cache_hits,
        }

    new_cnt = 0
    err_cnt = 0
    last_err = ""
    for ev in events:
        if ev.get("aiEvaluated"):
            continue
        if new_cnt >= MAX_AI_CALLS_PER_RUN:
            break
        ck = event_cache_key(ev)
        try:
            ai_res = call_gemini_for_event(ev, gemini_key)
            if ai_res:
                ai_res["analyzedAt"] = now_str
                ai_cache[ck] = ai_res
                apply_ai_to_event(ev, ai_res)
                new_cnt += 1
        except Exception as exc:
            err_cnt += 1
            last_err = str(exc)[:120]
        time.sleep(0.25)

    if new_cnt == 0 and cache_hits == 0 and err_cnt > 0:
        return {
            "ok": False,
            "mode": "keyword_fallback",
            "message": f"AI 채점 오류(키워드 폴백): {last_err}",
            "newAnalyzed": 0,
            "cacheHits": 0,
        }
    return {
        "ok": True,
        "mode": "gemini",
        "message": f"AI 채점 활성 ({GEMINI_MODEL} · 신규 {new_cnt}건 / 캐시 {cache_hits}건)",
        "newAnalyzed": new_cnt,
        "cacheHits": cache_hits,
    }


# ---------------------------------------------------------------------------
# v3 기능 2: 아침 브리핑 거시지표 카드 (yfinance 무료 공개 소스)
# ---------------------------------------------------------------------------
MACRO_SYMBOLS = [
    {"symbol": "^GSPC", "name": "S&P 500", "unit": ""},
    {"symbol": "^IXIC", "name": "나스닥", "unit": ""},
    {"symbol": "^SOX", "name": "SOX 반도체", "unit": ""},
    {"symbol": "^VIX", "name": "VIX", "unit": ""},
    {"symbol": "KRW=X", "name": "원·달러", "unit": "원"},
    {"symbol": "CL=F", "name": "WTI 유가", "unit": "$"},
    {"symbol": "^KS11", "name": "코스피", "unit": ""},
]


def fetch_macro_indicators(now_str: str) -> Tuple[Dict[str, Any], Optional[float], Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    kospi_close: Optional[float] = None
    try:
        import yfinance as yf
    except Exception as exc:
        for m in MACRO_SYMBOLS:
            items.append({
                "symbol": m["symbol"], "name": m["name"], "unit": m["unit"],
                "price": None, "changePct": None, "date": "", "ok": False,
            })
        return (
            {"updatedAtKST": now_str, "items": items},
            None,
            {"ok": False, "message": f"yfinance 미설치/로드 실패: {exc}"},
        )

    ok_cnt = 0
    for m in MACRO_SYMBOLS:
        sym = m["symbol"]
        try:
            hist = yf.Ticker(sym).history(period="7d", auto_adjust=False)
            if hist is None or hist.empty or "Close" not in hist.columns:
                raise ValueError("데이터 없음")
            closes = hist["Close"].dropna()
            if len(closes) == 0:
                raise ValueError("종가 비어있음")
            last_close = float(closes.iloc[-1])
            prev_close = float(closes.iloc[-2]) if len(closes) >= 2 else None
            chg_pct = ((last_close - prev_close) / prev_close * 100.0) if (prev_close and prev_close > 0) else None
            dt_str = str(closes.index[-1])[:10]
            if sym == "^KS11":
                kospi_close = round(last_close, 2)
            items.append({
                "symbol": sym,
                "name": m["name"],
                "unit": m["unit"],
                "price": round(last_close, 2),
                "changePct": round(chg_pct, 2) if chg_pct is not None else None,
                "date": dt_str,
                "ok": True,
            })
            ok_cnt += 1
        except Exception:
            items.append({
                "symbol": sym,
                "name": m["name"],
                "unit": m["unit"],
                "price": None,
                "changePct": None,
                "date": "",
                "ok": False,
            })

    status = {
        "ok": ok_cnt > 0,
        "message": f"거시지표 {ok_cnt}/{len(MACRO_SYMBOLS)}건 수집" if ok_cnt > 0 else "거시지표 수집 실패(확인필요)",
    }
    return {"updatedAtKST": now_str, "items": items}, kospi_close, status


# ---------------------------------------------------------------------------
# v3 기능 3: 코스피 대비 초과수익 & 점수 구간별 적중률 사후 채점
# ---------------------------------------------------------------------------
def score_bucket(total_score: float) -> str:
    if total_score >= 70.0:
        return "70+"
    if total_score >= 50.0:
        return "50-69"
    return "<50"


def update_score_history_and_evaluate(
    score_history: List[Dict[str, Any]],
    stocks: List[Dict[str, Any]],
    kospi_close: Optional[float],
    today_ymd: str,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    date_fmt = f"{today_ymd[:4]}-{today_ymd[4:6]}-{today_ymd[6:8]}"
    by_key: Dict[str, Dict[str, Any]] = {}
    for row in score_history:
        if isinstance(row, dict) and row.get("date") and row.get("code"):
            by_key[f"{row['date']}|{row['code']}"] = row

    # 종목별 1일 1건 중복 방지 저장/갱신
    for s in stocks:
        close_p = safe_int(s.get("price"), 0)
        if close_p <= 0:
            continue
        code = s.get("code", "")
        tot = safe_float(s.get("score", {}).get("total"), 0.0)
        key = f"{date_fmt}|{code}"
        existing = by_key.get(key)
        by_key[key] = {
            "date": date_fmt,
            "code": code,
            "name": s.get("name", code),
            "close": close_p,
            "kospiClose": kospi_close if kospi_close is not None else (existing.get("kospiClose") if existing else None),
            "totalScore": round(tot, 1),
            "bucket": score_bucket(tot),
        }

    all_rows = sorted(by_key.values(), key=lambda r: (r["date"], r["code"]))
    all_dates = sorted({r["date"] for r in all_rows})
    # 최대 최근 260거래일 유지
    if len(all_dates) > 260:
        keep_dates = set(all_dates[-260:])
        all_rows = [r for r in all_rows if r["date"] in keep_dates]
        all_dates = sorted(keep_dates)

    # 날짜+종목별 조회 테이블
    lookup: Dict[Tuple[str, str], Dict[str, Any]] = {(r["date"], r["code"]): r for r in all_rows}

    def eval_horizon(n_days: int) -> Dict[str, Any]:
        buckets_raw: Dict[str, List[Dict[str, Any]]] = {"70+": [], "50-69": [], "<50": []}
        samples: List[Dict[str, Any]] = []
        if len(all_dates) > n_days:
            for idx in range(len(all_dates) - n_days):
                d_start = all_dates[idx]
                d_end = all_dates[idx + n_days]
                for r in all_rows:
                    if r["date"] != d_start:
                        continue
                    fut = lookup.get((d_end, r["code"]))
                    if not fut:
                        continue
                    c0 = safe_float(r.get("close"), 0.0)
                    c1 = safe_float(fut.get("close"), 0.0)
                    if c0 <= 0 or c1 <= 0:
                        continue
                    stock_ret = (c1 - c0) / c0 * 100.0
                    k0 = r.get("kospiClose")
                    k1 = fut.get("kospiClose")
                    if k0 and k1 and float(k0) > 0:
                        kospi_ret = (float(k1) - float(k0)) / float(k0) * 100.0
                        excess = stock_ret - kospi_ret
                    else:
                        kospi_ret = None
                        excess = None
                    rec = {
                        "startDate": d_start,
                        "endDate": d_end,
                        "code": r["code"],
                        "name": r["name"],
                        "score": r["totalScore"],
                        "bucket": r["bucket"],
                        "stockReturnPct": round(stock_ret, 2),
                        "kospiReturnPct": round(kospi_ret, 2) if kospi_ret is not None else None,
                        "excessReturnPct": round(excess, 2) if excess is not None else None,
                    }
                    b = r["bucket"] if r["bucket"] in buckets_raw else "<50"
                    buckets_raw[b].append(rec)
                    samples.append(rec)

        buckets_out: Dict[str, Dict[str, Any]] = {}
        for b in ("70+", "50-69", "<50"):
            recs = buckets_raw[b]
            if not recs:
                buckets_out[b] = {
                    "count": 0, "hitCount": 0, "hitRatePct": None,
                    "avgReturnPct": None, "avgExcessPct": None,
                }
            else:
                hits = sum(1 for x in recs if x["stockReturnPct"] > 0)
                avg_ret = sum(x["stockReturnPct"] for x in recs) / len(recs)
                ex_vals = [x["excessReturnPct"] for x in recs if x["excessReturnPct"] is not None]
                avg_ex = (sum(ex_vals) / len(ex_vals)) if ex_vals else None
                buckets_out[b] = {
                    "count": len(recs),
                    "hitCount": hits,
                    "hitRatePct": round(hits / len(recs) * 100.0, 1),
                    "avgReturnPct": round(avg_ret, 2),
                    "avgExcessPct": round(avg_ex, 2) if avg_ex is not None else None,
                }
        samples.sort(key=lambda x: (x["endDate"], x["score"]), reverse=True)
        return {"buckets": buckets_out, "samples": samples[:30]}

    evaluation = {
        "totalRecords": len(all_rows),
        "tradingDaysRecorded": len(all_dates),
        "horizons": {
            "5d": eval_horizon(5),
            "20d": eval_horizon(20),
        },
    }
    return all_rows, evaluation



# ---------------------------------------------------------------------------
# v4 기능: 증권사 리포트 추출 · 3채널 브리핑 요약 · 섹터 영향 · 관망/재진입 조건
# ---------------------------------------------------------------------------
ANALYST_KEYWORDS = ["리포트", "목표가", "투자의견", "컨센서스", "증권사", "애널리스트", "목표주가"]
ANALYST_UP_KW = ["상향", "매수", "유지", "수혜", "강세", "기대", "성장", "호실적", "저평가"]
ANALYST_DOWN_KW = ["하향", "매도", "중립", "부진", "우려", "둔화", "적자", "축소", "조정"]

THEME_KEYWORDS = [
    "반도체", "2차전지", "배터리", "양극재", "음극재", "바이오", "임상", "FDA",
    "AI", "인공지능", "태양광", "신재생", "엔터", "BTS", "가전", "전장", "로봇",
    "금리", "환율", "유가", "관세", "트럼프", "연준", "FOMC", "실적", "수주",
    "코스피", "코스닥", "미국증시", "나스닥", "수급", "외국인", "기관", "매집", "눌림", "돌파",
]

SECTOR_BY_CODE = {
    "290550": "IT부품/로봇",
    "121600": "2차전지/소재",
    "322000": "신재생/태양광",
    "096530": "바이오/진단",
    "328130": "의료AI/바이오",
    "352820": "엔터/콘텐츠",
    "373220": "2차전지/배터리",
    "003670": "2차전지/소재",
    "068270": "바이오/제약",
    "066570": "가전/전장",
    "036810": "반도체/장비",
    "247540": "2차전지/소재",
}


def parse_naver_research_html(html_text: str, code: str) -> List[Dict[str, Any]]:
    """네이버 금융 리서치 종목분석 테이블 HTML에서 실제 리포트(제목/증권사/작성일/링크) 추출."""
    results: List[Dict[str, Any]] = []
    # <table class="type_1"> 내 각 <tr> 파싱
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", html_text, flags=re.DOTALL | re.IGNORECASE)
    for row_html in rows:
        if "company_read.naver" not in row_html:
            continue
        link_m = re.search(
            r'href=["\'](company_read\.naver\?[^"\']+)["\'][^>]*>(.*?)</a>',
            row_html,
            flags=re.DOTALL | re.IGNORECASE,
        )
        if not link_m:
            continue
        rel_url = html_lib.unescape(link_m.group(1)).strip()
        raw_title = re.sub(r"<[^>]+>", "", link_m.group(2))
        title = html_lib.unescape(re.sub(r"\s+", " ", raw_title)).strip()
        if not title:
            continue

        # <td> 텍스트 추출 (일반 컬럼: 종목명 | 제목 | 증권사 | 첨부PDF | 작성일 | 조회수)
        tds = re.findall(r"<td[^>]*>(.*?)</td>", row_html, flags=re.DOTALL | re.IGNORECASE)
        td_texts = [
            html_lib.unescape(re.sub(r"<[^>]+>", "", t)).strip()
            for t in tds
        ]
        broker = ""
        pub_date = ""
        for txt in td_texts:
            if not pub_date and re.match(r"^\d{2}\.\d{2}\.\d{2}$", txt):
                yy, mm, dd = txt.split(".")
                pub_date = f"20{yy}-{mm}-{dd}"
            elif not broker and ("증권" in txt or "투자" in txt or "리서치" in txt) and len(txt) <= 20:
                broker = txt

        up_hits = sum(1 for k in ANALYST_UP_KW if k in title)
        dn_hits = sum(1 for k in ANALYST_DOWN_KW if k in title)
        direction = "상향/긍정" if up_hits > dn_hits else ("하향/주의" if dn_hits > up_hits else "중립/확인")

        # PDF 링크가 있으면 우선 제공, 없으면 리포트 본문 링크 제공
        pdf_m = re.search(r'href=["\'](https://stock\.pstatic\.net/stock-research/company/[^"\']+\.pdf)["\']', row_html, flags=re.IGNORECASE)
        full_url = pdf_m.group(1) if pdf_m else f"https://finance.naver.com/research/{rel_url}"

        results.append({
            "title": title,
            "source": broker or "네이버리서치",
            "url": full_url,
            "pubDate": pub_date,
            "direction": direction,
            "origin": "naver_research",
        })
        if len(results) >= 4:
            break
    return results


def fetch_naver_research_notes(code: str) -> List[Dict[str, Any]]:
    url = f"https://finance.naver.com/research/company_list.naver?searchType=itemCode&itemCode={code}"
    headers = {"User-Agent": USER_AGENT, "Referer": "https://finance.naver.com/"}
    resp = requests.get(url, headers=headers, timeout=10)
    resp.raise_for_status()
    raw = resp.content
    text = None
    for enc in ("cp949", "euc-kr", "utf-8"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw.decode("cp949", errors="ignore")
    return parse_naver_research_html(text, code)


def fetch_analyst_notes(watchlist: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """
    증권사 애널리스트 리포트 2중 실제 수집 (가짜 목표가·가짜 리포트 생성 절대 금지):
    1) 네이버 금융 리서치 종목분석 공개 페이지 (EUC-KR/CP949)
    2) Google News RSS 리포트 전용 쿼리 (when:30d)
    """
    by_code: Dict[str, List[Dict[str, Any]]] = {w["code"]: [] for w in watchlist}
    headers = {"User-Agent": USER_AGENT}
    for item in watchlist:
        code = item["code"]
        name = item["name"]
        collected: List[Dict[str, Any]] = []
        seen_titles = set()

        # 1) 네이버 금융 리서치 우선 수집
        try:
            nr = fetch_naver_research_notes(code)
            for r in nr:
                key = r["title"].strip()
                if key and key not in seen_titles:
                    seen_titles.add(key)
                    collected.append(r)
        except Exception:
            pass

        # 2) Google News RSS 리포트 전용 쿼리 (when:30d)
        query = f'"{name}" (목표주가 OR 투자의견 OR 리포트 OR 컨센서스 OR 증권사) when:30d'
        url = (
            "https://news.google.com/rss/search?q="
            + urllib.parse.quote(query)
            + "&hl=ko&gl=KR&ceid=KR:ko"
        )
        try:
            resp = requests.get(url, headers=headers, timeout=10)
            resp.raise_for_status()
            root = ET.fromstring(resp.content)
            for node in root.findall("./channel/item")[:8]:
                title = (node.findtext("title") or "").strip()
                link = (node.findtext("link") or "").strip()
                pub_date = (node.findtext("pubDate") or "").strip()
                source_el = node.find("source")
                source_name = (source_el.text or "").strip() if source_el is not None else ""
                if not any(kw in title for kw in ANALYST_KEYWORDS):
                    continue
                clean_title = re.sub(r"\s*-\s*[^-]+$", "", title).strip()
                if not clean_title or clean_title in seen_titles:
                    continue
                seen_titles.add(clean_title)
                up_hits = sum(1 for k in ANALYST_UP_KW if k in clean_title)
                dn_hits = sum(1 for k in ANALYST_DOWN_KW if k in clean_title)
                direction = "상향/긍정" if up_hits > dn_hits else ("하향/주의" if dn_hits > up_hits else "중립/확인")
                collected.append({
                    "title": clean_title,
                    "source": source_name or "언론/리서치",
                    "url": link,
                    "pubDate": pub_date,
                    "direction": direction,
                    "origin": "google_news_rss",
                })
                if len(collected) >= 5:
                    break
        except Exception:
            pass

        by_code[code] = collected[:5]
        time.sleep(0.10)
    return by_code


def build_youtube_briefing(
    videos: List[Dict[str, Any]],
    watchlist: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """3개 채널별 최근 영상 요약 + 테마 태그 + 매칭된 추적 종목 목록 구조화 (RSS 제목·설명 기준)."""
    briefing: List[Dict[str, Any]] = []
    for ch in YOUTUBE_CHANNELS:
        ch_videos = [v for v in videos if v.get("channelId") == ch["channelId"]][:5]
        combined_text = " ".join(
            f"{v.get('title', '')} {v.get('description', '')}" for v in ch_videos
        )
        themes = [kw for kw in THEME_KEYWORDS if kw.lower() in combined_text.lower()][:6]

        matched_stocks: List[Dict[str, str]] = []
        seen_codes = set()
        for item in watchlist:
            kws = [item["name"], item["code"]] + list(item.get("keywords", []))
            if any(k and k.lower() in combined_text.lower() for k in kws):
                if item["code"] not in seen_codes:
                    seen_codes.add(item["code"])
                    matched_stocks.append({"code": item["code"], "name": item["name"]})

        if ch_videos:
            top_titles = " · ".join(v.get("title", "")[:34] for v in ch_videos[:2])
            summary = f"최근 {len(ch_videos)}편 수집 (RSS 제목·설명 기준): {top_titles}"
        else:
            summary = "최근 영상 RSS 미수신 (확인필요)"

        briefing.append({
            "channel": ch["name"],
            "shortName": ch["shortName"],
            "channelId": ch["channelId"],
            "videoCount": len(ch_videos),
            "sourceNote": "RSS 제목·설명 기준 (자막 미제공)",
            "themes": themes,
            "matchedStocks": matched_stocks,
            "summary": summary,
            "recentVideos": [
                {
                    "title": v.get("title", ""),
                    "url": v.get("url", ""),
                    "published": (v.get("published", "") or "")[:10],
                }
                for v in ch_videos[:3]
            ],
        })
    return briefing


def build_sector_briefing(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """이슈/뉴스/공시를 섹터별로 묶어 호재·악재·중립 영향 요약."""
    grouped: Dict[str, Dict[str, Any]] = {}
    for ev in events:
        code = ev.get("code", "")
        sec = SECTOR_BY_CODE.get(code, "기타")
        if sec not in grouped:
            grouped[sec] = {
                "sector": sec,
                "total": 0,
                "pos": 0,
                "neg": 0,
                "neutral": 0,
                "stocks": set(),
                "titles": [],
            }
        g = grouped[sec]
        g["total"] += 1
        imp = ev.get("impact", "중립")
        if imp == "호재":
            g["pos"] += 1
        elif imp == "악재":
            g["neg"] += 1
        else:
            g["neutral"] += 1
        if ev.get("name"):
            g["stocks"].add(ev["name"])
        if len(g["titles"]) < 2:
            g["titles"].append(ev.get("title", ""))

    out: List[Dict[str, Any]] = []
    for g in sorted(grouped.values(), key=lambda x: x["total"], reverse=True):
        if g["pos"] > g["neg"]:
            bias = "호재 우세"
            note = f"긍정 재료({g['pos']}건)가 부정({g['neg']}건)보다 많아 수급 유입 시 우호적 흐름 가능"
        elif g["neg"] > g["pos"]:
            bias = "악재 경계"
            note = f"부정/주의 재료({g['neg']}건)가 우세해 추격 매수보다 하단 지지 확인 권장"
        else:
            bias = "중립/혼조"
            note = "재료 방향성이 엇갈리거나 중립적이어서 실제 공시·수급 확인 필요"
        out.append({
            "sector": g["sector"],
            "total": g["total"],
            "pos": g["pos"],
            "neg": g["neg"],
            "neutral": g["neutral"],
            "bias": bias,
            "note": note,
            "stocks": sorted(g["stocks"]),
            "sampleTitles": g["titles"],
        })
    return out


def build_watch_and_resistance_analysis(
    price: int,
    supply: Dict[str, Any],
    tech: Dict[str, Any],
    score: Dict[str, Any],
) -> Dict[str, Any]:
    """관망 사유(왜 관망인지), 추후 타점 조건(어떤 자리가 타점인지), 저항/매물대 근거 생성."""
    bd = score.get("breakdown", {})
    watch_reasons: List[str] = []
    future_conditions: List[str] = []

    if tech.get("excluded"):
        watch_reasons.append(f"제외 경고 발생: {', '.join(tech.get('excludeReasons', []))}")
        future_conditions.append("경고 사유 해소(거래량 감소·바닥 재다지기·악재 소화) 확인 전까지 관망")

    sup_sc = safe_float(bd.get("supply", {}).get("score"), 0.0)
    if sup_sc < 18.0:
        watch_reasons.append(f"수급 점수 부족({sup_sc:.1f}/30점): 최근 20일 외+기 누적/연속성 약함")
        future_conditions.append("20일 외+기 수급 양전환 및 양수일 10/20일 이상 회복 시 재검토")

    news_sc = safe_float(bd.get("news", {}).get("score"), 0.0)
    if news_sc < 12.0:
        watch_reasons.append(f"뉴스·일정 재료 부족({news_sc:.1f}/20점)")
        future_conditions.append("신규 수주·실적·공시 등 확인 가능한 호재 재료 동반 시")

    yt_sc = safe_float(bd.get("youtube", {}).get("score"), 0.0)
    if yt_sc < 6.0:
        watch_reasons.append(f"영상 모멘텀 약함({yt_sc:.1f}/15점): 최근 3채널 직접 언급 미확인")

    ema112 = int(round(safe_float(tech.get("ema112"), 0.0)))
    ema224 = int(round(safe_float(tech.get("ema224"), 0.0)))
    ema448 = int(round(safe_float(tech.get("ema448"), 0.0)))
    box_high = int(round(safe_float(tech.get("boxHigh"), 0.0)))
    box_low = int(round(safe_float(tech.get("boxLow"), 0.0)))

    if ema112 > 0 and not tech.get("above112"):
        watch_reasons.append(f"EMA112({ema112:,}원) 하회 구간")
        future_conditions.append(f"EMA112({ema112:,}원) 돌파 후 눌림 지지 확인 시 타점 전환")
    if ema224 > 0 and not tech.get("above224"):
        watch_reasons.append(f"EMA224({ema224:,}원) 하회 구간")
        future_conditions.append(f"EMA224({ema224:,}원) 안착 및 거래량 동반 양봉 출현 시")

    if not tech.get("referenceBar"):
        watch_reasons.append("최근 90거래일 내 뚜렷한 기준봉(거래량 200%↑·양봉 3%↑) 미확인")
        future_conditions.append("거래량 200~300%↑ 기준봉 출현 후 시가 지지 구간에서 분할 접근")

    if not watch_reasons:
        watch_reasons.append(f"종합 점수 {score.get('total', 0):.1f}점으로 추천 기준(70점) 근접/미달")
    if not future_conditions:
        future_conditions.append("70점 이상 진입 및 1·2차 매물대 돌파 전 눌림 지지 확인 시")

    resistance_notes: List[str] = []
    vp = tech.get("strategy", {}).get("volumeProfileLevels") or []
    if vp:
        resistance_notes.append("매물대 저항: " + " / ".join(f"{int(v):,}원" for v in vp))
    if box_high > 0:
        resistance_notes.append(f"최근 60일 박스 상단(전고점 저항): {box_high:,}원 (하단 지지 {box_low:,}원)")
    if ema112 > 0:
        resistance_notes.append(
            f"장기이평 저항/지지: EMA112 {ema112:,}원 · EMA224 {ema224:,}원 · EMA448 {ema448:,}원"
        )

    return {
        "watchReasons": watch_reasons,
        "futureTriggerConditions": future_conditions,
        "resistanceSummary": resistance_notes,
    }



def build_mid_long_term_pick(
    price: int,
    supply: Dict[str, Any],
    tech: Dict[str, Any],
) -> Dict[str, Any]:
    """
    세력 관점 중장기 타점 (EMA112/224/448 + 300%↑ 매집봉 + 밥그릇 2·3번 바닥/돌파 + 20일 외+기 수급).
    상태: '중장기 타점 추천' | '바닥 매집 관찰' | '고점·설거지 경고' | '관망'
    """
    ema112 = safe_float(tech.get("ema112"), 0.0)
    ema224 = safe_float(tech.get("ema224"), 0.0)
    ema448 = safe_float(tech.get("ema448"), 0.0)
    accum_cnt = safe_int(tech.get("accumCount"), 0)
    gongguri = bool(tech.get("gongguri", False))
    seolgeoji = bool(tech.get("seolgeojiWarning", False))
    above112 = bool(tech.get("above112", False))
    above224 = bool(tech.get("above224", False))
    above448 = bool(tech.get("above448", False))
    box_low = safe_int(tech.get("boxLow"), 0)
    box_high = safe_int(tech.get("boxHigh"), 0)
    fi20 = safe_int(supply.get("fi20d"), 0)
    fi_pos_days = safe_int(supply.get("fiPosDays"), 0)
    sup_days = max(1, safe_int(supply.get("daysCount"), 0))
    ref_bar = tech.get("referenceBar")

    sup_strong = fi20 > 0 and fi_pos_days >= min(11, max(1, int(sup_days * 0.55)))

    # 밥그릇 2·3번 자리 판정
    if seolgeoji or (tech.get("heavyBearBar") and not gongguri):
        status = "고점·설거지 경고"
        bowl_stage = "고점/이탈 주의"
        rationale = "고점권 대량거래 음봉·윗꼬리 또는 수급 이탈 신호로 세력 물량 소화(설거지) 가능성이 있어 중장기 진입을 보류합니다."
    elif (above112 and above224) and (accum_cnt >= 1 or gongguri) and sup_strong and not tech.get("excluded"):
        status = "중장기 타점 추천"
        bowl_stage = "밥그릇 3번(돌파·안착 초기)"
        rationale = (
            f"장기이평(EMA112·224) 위 안착과 20일 외+기 누적 순매수({fi20:+,}주, {fi_pos_days}/{sup_days}일 양수)"
            + (f", 300%↑ 매집봉 {accum_cnt}회" if accum_cnt else "")
            + "가 동반된 세력 중장기 전환 구간입니다."
        )
    elif (gongguri or accum_cnt >= 1) and (not above448 or not above224):
        status = "바닥 매집 관찰"
        bowl_stage = "밥그릇 2번(바닥 매집·공구리)"
        rationale = (
            f"바닥권에서 매집봉({accum_cnt}회)·공구리 흔적이 확인됩니다. "
            "아직 장기이평(224·448일선) 완전 돌파 전이므로 분할 관찰하며 거래량 동반 돌파 시 중장기 비중 확대를 검토하세요."
        )
    else:
        status = "관망"
        bowl_stage = "1번 하락/초기 횡보"
        rationale = "세력 매집봉과 장기 수급 연속성이 아직 뚜렷하지 않아 추세 전환 신호 확인 후 접근하는 것이 안전합니다."

    # 진입 구간 / 장기 손절가 / 중장기 목표가
    base_p = float(price if price > 0 else 0)
    if base_p > 0:
        entry_lo = round_tick_krx(min(base_p * 0.96, ema112 if (ema112 > base_p * 0.85) else base_p * 0.96))
        entry_hi = round_tick_krx(max(entry_lo, base_p * 1.01))
        entry_range = f"{entry_lo:,}원 ~ {entry_hi:,}원"

        if ref_bar and ref_bar.get("open", 0) > 0:
            mlt_stop = int(ref_bar["open"])
            mlt_stop_basis = f"기준봉({ref_bar['mmdd']}) 시가 이탈"
        elif box_low > 0:
            mlt_stop = round_tick_krx(box_low)
            mlt_stop_basis = "바닥 박스 하단 이탈"
        else:
            mlt_stop = 0
            mlt_stop_basis = "기준봉 확인필요"

        t1_raw = max(base_p * 1.18, ema224 * 1.08 if ema224 > base_p else base_p * 1.18, box_high if box_high > base_p * 1.08 else 0)
        t2_raw = max(t1_raw * 1.22, ema448 * 1.25 if ema448 > t1_raw else t1_raw * 1.22)
        t1 = round_tick_krx(t1_raw)
        t2 = round_tick_krx(t2_raw)
    else:
        entry_range = "-"
        mlt_stop = 0
        mlt_stop_basis = "확인필요"
        t1 = 0
        t2 = 0

    return {
        "status": status,
        "bowlStage": bowl_stage,
        "entryRange": entry_range,
        "stopPrice": mlt_stop,
        "stopBasis": mlt_stop_basis,
        "target1": t1,
        "target2": t2,
        "rationale": rationale,
        "accumCount": accum_cnt,
        "gongguri": gongguri,
        "supplyStrong": sup_strong,
    }


# ---------------------------------------------------------------------------
# 메인 실행
# ---------------------------------------------------------------------------
def main() -> int:
    load_dotenv_local()
    dt = now_kst()
    now_str = fmt_kst(dt)
    today_ymd = dt.strftime("%Y%m%d")
    market_session = detect_market_session(dt)

    print(f"=== v5 업데이트 시작: {now_str} | 세션: {market_session} ===")

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    prev_latest: Dict[str, Any] = read_json(LATEST_DATA_PATH, {})
    supply_history: Dict[str, Dict[str, Any]] = read_json(SUPPLY_HISTORY_PATH, {})
    if not isinstance(supply_history, dict):
        supply_history = {}
    prev_stocks_by_code: Dict[str, Dict[str, Any]] = {
        s["code"]: s for s in prev_latest.get("stocks", []) if isinstance(s, dict) and "code" in s
    }

    kis_key = os.environ.get("KIS_APP_KEY", "").strip()
    kis_secret = os.environ.get("KIS_APP_SECRET", "").strip()
    dart_key = os.environ.get("DART_API_KEY", "").strip()
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    ai_cache = read_json(AI_CACHE_PATH, {})
    if not isinstance(ai_cache, dict):
        ai_cache = {}
    score_history = read_json(SCORE_HISTORY_PATH, [])
    if not isinstance(score_history, list):
        score_history = []

    source_status: Dict[str, Dict[str, Any]] = {
        "kis": {"ok": False, "message": ""},
        "news": {"ok": False, "message": ""},
        "youtube": {"ok": False, "message": ""},
        "dart": {"ok": False, "message": "선택 사항 (DART_API_KEY 미설정)"},
    }

    # 1) 뉴스 · YouTube 3채널 · DART 먼저 수집 (종목별 점수 산출에 활용)
    news_events, news_ok, news_msg = fetch_google_news_events(WATCHLIST, dt)
    source_status["news"] = {"ok": news_ok, "message": news_msg}
    if not news_ok and prev_latest.get("events"):
        news_events = [e for e in prev_latest.get("events", []) if e.get("type") == "news"]

    videos, yt_ok, yt_msg = fetch_youtube_videos()
    source_status["youtube"] = {"ok": yt_ok, "message": yt_msg}
    if not yt_ok and prev_latest.get("videos"):
        videos = prev_latest.get("videos", [])
    youtube_briefing = build_youtube_briefing(videos, WATCHLIST)
    analyst_notes_by_code = fetch_analyst_notes(WATCHLIST)

    dart_events, dart_ok, dart_msg = fetch_dart_disclosures(dart_key, dt)
    source_status["dart"] = {"ok": dart_ok, "message": dart_msg}

    all_events = dart_events + news_events
    all_events.sort(key=lambda x: (x.get("date", ""), x.get("name", "")))

    # v3: Gemini AI 재료 정밀 채점 (미설정 시 키워드 기본 폴백)
    ai_status = enrich_events_with_gemini(all_events, gemini_key, ai_cache, now_str)
    source_status["ai"] = ai_status
    print(f"[AI] {ai_status['message']}")

    # v3: 거시지표 카드 (yfinance)
    macro_data, kospi_close, macro_status = fetch_macro_indicators(now_str)
    source_status["macro"] = macro_status
    print(f"[MACRO] {macro_status['message']}")

    sector_briefing = build_sector_briefing(all_events)
    events_by_code: Dict[str, List[Dict[str, Any]]] = {}
    for ev in all_events:
        events_by_code.setdefault(ev["code"], []).append(ev)

    # 2) KIS 실전 시세/수급/일봉 수집 & 100점 종합 스코어링
    updated_stocks: List[Dict[str, Any]] = []
    kis_ok_count = 0
    kis_err_samples: List[str] = []
    any_provisional = False

    if not kis_key or not kis_secret:
        source_status["kis"] = {
            "ok": False,
            "message": "KIS_APP_KEY 또는 KIS_APP_SECRET 환경변수 미설정 (기존 정상 데이터 보존)",
        }
        print("[KIS] API 키 미설정 — 가짜 데이터를 생성하지 않고 기존 데이터를 보존합니다.")
        updated_stocks = prev_latest.get("stocks", [])
    else:
        client = KISClient(kis_key, kis_secret)
        try:
            client.ensure_token()
            for item in WATCHLIST:
                code = item["code"]
                name = item["name"]
                market = item["market"]
                prev_s = prev_stocks_by_code.get(code, {})
                stock_events = events_by_code.get(code, [])
                matched_videos = match_videos_for_stock(item, videos)
                try:
                    price_info = client.inquire_price(code)
                    investor_rows = client.inquire_investor(code)
                    estimate_row: Optional[Dict[str, Any]] = None
                    if market_session == "장중":
                        try:
                            estimate_row = client.inquire_investor_estimate(code)
                        except Exception as est_exc:
                            print(f"[KIS] {name}({code}) 가집계 조회 생략: {est_exc}")

                    candles = client.inquire_daily_chart(code)
                    supply_summary = update_supply_history_for_stock(
                        supply_history, code, investor_rows, estimate_row,
                        today_ymd, market_session, now_str,
                    )
                    if supply_summary.get("isProvisional"):
                        any_provisional = True

                    tech = analyze_technicals(candles, price_info, supply_summary, stock_events)
                    score = compute_composite_score(
                        supply_summary, tech, stock_events, matched_videos, news_ok, yt_ok
                    )

                    stock_obj: Dict[str, Any] = {
                        "code": code,
                        "name": name,
                        "market": market,
                        "price": safe_int(price_info.get("stck_prpr"), prev_s.get("price", 0)),
                        "change": safe_int(price_info.get("prdy_vrss"), 0),
                        "changePct": safe_float(price_info.get("prdy_ctrt"), 0.0),
                        "open": safe_int(price_info.get("stck_oprc"), 0),
                        "high": safe_int(price_info.get("stck_hgpr"), 0),
                        "low": safe_int(price_info.get("stck_lwpr"), 0),
                        "volume": safe_int(price_info.get("acml_vol"), 0),
                        "tradingValue": safe_int(price_info.get("acml_tr_pbmn"), 0),
                        "marketCapEok": safe_int(price_info.get("hts_avls"), 0),
                        "sector": str(price_info.get("bstp_kor_isnm", "")).strip(),
                        "supply": supply_summary,
                        "tech": tech,
                        "score": score,
                        "matchedVideos": matched_videos,
                        "analystNotes": analyst_notes_by_code.get(code, []),
                        "midLongTerm": build_mid_long_term_pick(
                            safe_int(price_info.get("stck_prpr"), prev_s.get("price", 0)),
                            supply_summary, tech
                        ),
                        "analysis": build_watch_and_resistance_analysis(
                            safe_int(price_info.get("stck_prpr"), prev_s.get("price", 0)),
                            supply_summary, tech, score
                        ),
                        "naverChartDay": f"https://ssl.pstatic.net/imgfinance/chart/item/candle/day/{code}.png",
                        "naverChartWeek": f"https://ssl.pstatic.net/imgfinance/chart/item/candle/week/{code}.png",
                        "naverChartMonth": f"https://ssl.pstatic.net/imgfinance/chart/item/candle/month/{code}.png",
                        "updatedAtKST": now_str,
                    }

                    if stock_obj["price"] <= 0 and prev_s.get("price", 0) > 0:
                        stock_obj = merge_non_empty(prev_s, stock_obj)
                        stock_obj["price"] = prev_s["price"]

                    updated_stocks.append(stock_obj)
                    kis_ok_count += 1
                    print(
                        f"[KIS] OK {name}({code}) {stock_obj['price']:,}원 ({stock_obj['changePct']:+.2f}%) | "
                        f"총점 {score['total']:.1f}점 [{score['verdict']}] | 수급:{supply_summary['status']}"
                    )
                except Exception as stock_exc:
                    err_txt = f"{name}({code}): {stock_exc}"
                    print(f"[KIS] 오류 {err_txt}")
                    kis_err_samples.append(err_txt)
                    if prev_s:
                        updated_stocks.append(prev_s)

            if kis_ok_count > 0:
                msg = f"성공 ({kis_ok_count}/{len(WATCHLIST)}종목)"
                if kis_err_samples:
                    msg += f" / 일부 오류 {len(kis_err_samples)}건"
                source_status["kis"] = {"ok": True, "message": msg}
            else:
                source_status["kis"] = {
                    "ok": False,
                    "message": f"전체 실패: {kis_err_samples[0][:140] if kis_err_samples else '알 수 없는 오류'}",
                }
        except Exception as auth_exc:
            source_status["kis"] = {"ok": False, "message": f"인증/토큰 실패: {str(auth_exc)[:160]}"}
            print(f"[KIS] 치명적 오류: {auth_exc}")
            updated_stocks = prev_latest.get("stocks", [])

    # 정렬: 진입 가능(70↑, 경고 없음) 우선 → 총점 높은 순
    updated_stocks.sort(
        key=lambda s: (
            0 if s.get("score", {}).get("buyable") else (2 if s.get("tech", {}).get("excluded") else 1),
            -float(s.get("score", {}).get("total", 0.0)),
            -int(s.get("supply", {}).get("fi20d", 0)),
        )
    )

    if not updated_stocks:
        overall_supply_status = "대기"
        overall_provisional = False
    elif market_session == "장중" or any_provisional:
        overall_supply_status = "잠정"
        overall_provisional = True
    else:
        overall_supply_status = "확정"
        overall_provisional = False

    summary = {
        "total": len(updated_stocks),
        "buyable": sum(1 for s in updated_stocks if s.get("score", {}).get("buyable")),
        "watch": sum(1 for s in updated_stocks if not s.get("score", {}).get("buyable")),
        "excluded": sum(1 for s in updated_stocks if s.get("tech", {}).get("excluded")),
        "stage3": sum(1 for s in updated_stocks if not s.get("tech", {}).get("excluded") and s.get("tech", {}).get("stage") == "타점"),
        "stage2": sum(1 for s in updated_stocks if not s.get("tech", {}).get("excluded") and s.get("tech", {}).get("stage") == "대기"),
        "stage1": sum(1 for s in updated_stocks if not s.get("tech", {}).get("excluded") and s.get("tech", {}).get("stage") == "관찰"),
    }

    # v3: 코스피 대비 초과수익 & 점수 구간별 적중률 사후 채점 누적
    score_history, score_evaluation = update_score_history_and_evaluate(
        score_history, updated_stocks, kospi_close, today_ymd
    )

    latest_payload = {
        "schemaVersion": "5.0",
        "youtubeBriefing": youtube_briefing,
        "sectorBriefing": sector_briefing,
        "macro": macro_data,
        "scoreEvaluation": score_evaluation,
        "initialized": len(updated_stocks) > 0,
        "updatedAtKST": now_str,
        "tradeDate": today_ymd,
        "marketSession": market_session,
        "supplyStatus": overall_supply_status,
        "isProvisional": overall_provisional,
        "scoringWeights": {
            "supply": WEIGHT_SUPPLY,
            "news": WEIGHT_NEWS,
            "youtube": WEIGHT_YOUTUBE,
            "technical": WEIGHT_TECH,
            "recommendThreshold": RECOMMEND_THRESHOLD,
        },
        "sourceStatus": source_status,
        "summary": summary,
        "stocks": updated_stocks,
        "events": all_events,
        "videos": videos,
    }

    write_json_atomic(SUPPLY_HISTORY_PATH, supply_history)
    write_json_atomic(AI_CACHE_PATH, ai_cache)
    write_json_atomic(SCORE_HISTORY_PATH, score_history)
    write_json_atomic(LATEST_DATA_PATH, latest_payload)
    print(
        f"=== v5 완료: 종목 {summary['total']}개 (진입가능 {summary['buyable']} / 관망 {summary['watch']}) | "
        f"일정 {len(all_events)}건 | 영상 {len(videos)}건 | 수급 {overall_supply_status} ==="
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
