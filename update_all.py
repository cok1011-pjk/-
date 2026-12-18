#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
종목검색기 클라우드 자동 갱신 스크립트 (GitHub Actions / 로컬 공용)
- pykrx로 20영업일 수급(외인·기관·연기금·투신·개인), 외국인 지분율 및 20일 변화,
  일봉 EMA(112/224/448), 거래량 300%↑ 매집봉, 박스권/기준봉 가격대를 수집합니다.
- 휴장일 또는 네트워크 실패 시 가짜 데이터를 만들지 않고 기존 data/latest_data.json을 보존합니다.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

try:
    from pykrx import stock as krx
except ImportError:
    print("[ERROR] pykrx가 설치되어 있지 않습니다. pip install -r requirements.txt", file=sys.stderr)
    sys.exit(1)

KST = timezone(timedelta(hours=9))
OUTPUT_PATH = Path("data/latest_data.json")

# 기본 감시 대상 12종목 (기존 종목검색기 실데이터 종목과 동일)
TARGET_TICKERS: List[Dict[str, str]] = [
    {"code": "290550", "name": "디케이티", "market": "KOSDAQ", "sector": "반도체·IT부품(AI/디바이스)", "pattern": "yeok", "tech": "단테추천"},
    {"code": "121600", "name": "나노신소재", "market": "KOSDAQ", "sector": "2차전지 소재(CNT 도전재)", "pattern": "odori", "tech": "오돌이"},
    {"code": "322000", "name": "HD현대에너지솔루션", "market": "KOSPI", "sector": "신재생·전력/에너지", "pattern": "yeok", "tech": "역매공파"},
    {"code": "096530", "name": "씨젠", "market": "KOSDAQ", "sector": "바이오·진단", "pattern": "yeok", "tech": "단테추천"},
    {"code": "328130", "name": "루닛", "market": "KOSDAQ", "sector": "AI 의료·바이오", "pattern": "yeok", "tech": "역매공파"},
    {"code": "352820", "name": "하이브", "market": "KOSPI", "sector": "엔터·미디어", "pattern": "yeok", "tech": "역매공파"},
    {"code": "373220", "name": "LG에너지솔루션", "market": "KOSPI", "sector": "2차전지 대형주(ESS·배터리)", "pattern": "odori", "tech": "오돌이"},
    {"code": "003670", "name": "포스코퓨처엠", "market": "KOSPI", "sector": "2차전지 소재(양극재·음극재)", "pattern": "odori", "tech": "오돌이"},
    {"code": "068270", "name": "셀트리온", "market": "KOSPI", "sector": "바이오 대형주", "pattern": "yeok", "tech": "단테추천"},
    {"code": "066570", "name": "LG전자", "market": "KOSPI", "sector": "AI 가전·냉각공조(HVAC)·전장", "pattern": "yeok", "tech": "역매공파"},
    {"code": "036810", "name": "에프에스티", "market": "KOSDAQ", "sector": "반도체 장비·EUV 펠리클", "pattern": "odori", "tech": "오돌이"},
    {"code": "247540", "name": "에코프로비엠", "market": "KOSDAQ", "sector": "2차전지 양극재", "pattern": "odori", "tech": "오돌이"},
]


def round_krw(price: float) -> int:
    """호가 단위 근사 반올림"""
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


def load_existing() -> Dict[str, Any]:
    if OUTPUT_PATH.exists():
        try:
            with OUTPUT_PATH.open("r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def get_last_business_date(now_kst: datetime) -> Optional[str]:
    """최근 실제 거래일 YYYYMMDD 반환 (실패 시 None)"""
    end = now_kst.strftime("%Y%m%d")
    start = (now_kst - timedelta(days=15)).strftime("%Y%m%d")
    try:
        df = krx.get_market_ohlcv_by_date(start, end, "005930")
        if df is not None and not df.empty:
            return df.index[-1].strftime("%Y%m%d")
    except Exception as exc:
        print(f"[WARN] 최근 거래일 조회 실패: {exc}", file=sys.stderr)
    return None


def analyze_ticker(meta: Dict[str, str], end_date: str) -> Optional[Dict[str, Any]]:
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

    # EMA 112 / 224 / 448
    ema112 = float(close.ewm(span=112, adjust=False).mean().iloc[-1]) if len(close) >= 112 else None
    ema224 = float(close.ewm(span=224, adjust=False).mean().iloc[-1]) if len(close) >= 224 else None
    ema448 = float(close.ewm(span=448, adjust=False).mean().iloc[-1]) if len(close) >= 448 else None

    # 최근 90거래일 전일 대비 300%↑ 거래량 매집봉 횟수
    vol_ratio = vol / vol.shift(1).replace(0, np.nan)
    recent_90 = vol_ratio.tail(90)
    spike_300_count = int((recent_90 >= 3.0).sum())

    # 박스권 / 기준봉 기반 가격대 계산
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

    # 20영업일 투자자별 순매수 (억 원)
    fx_buy = inst_buy = pension = trust = retail = 0.0
    try:
        inv = krx.get_market_trading_value_by_date(start_supply, end_date, code)
        if inv is not None and not inv.empty:
            inv20 = inv.tail(20)
            if "외국인합계" in inv20.columns:
                fx_buy = float(inv20["외국인합계"].sum()) / 1e8
            if "기관합계" in inv20.columns:
                inst_buy = float(inv20["기관합계"].sum()) / 1e8
            if "연기금" in inv20.columns:
                pension = float(inv20["연기금"].sum()) / 1e8
            elif "연기금 등" in inv20.columns:
                pension = float(inv20["연기금 등"].sum()) / 1e8
            if "투신" in inv20.columns:
                trust = float(inv20["투신"].sum()) / 1e8
            if "개인" in inv20.columns:
                retail = float(inv20["개인"].sum()) / 1e8
    except Exception as exc:
        print(f"[WARN] {code} 투자자 수급 조회 실패: {exc}", file=sys.stderr)

    # 외국인 보유 지분율 및 20일 변화(%p)
    fx_ratio = 0.0
    fx_chg = 0.0
    try:
        exh = krx.get_exhaustion_rates_of_foreign_investment_by_date(start_supply, end_date, code)
        if exh is not None and not exh.empty and "지분율" in exh.columns:
            exh20 = exh.tail(20)
            fx_ratio = float(exh20["지분율"].iloc[-1])
            fx_chg = fx_ratio - float(exh20["지분율"].iloc[0])
    except Exception as exc:
        print(f"[WARN] {code} 외인지분율 조회 실패: {exc}", file=sys.stderr)

    # 시가총액 (억 원)
    mcap_eok = 0
    try:
        cap = krx.get_market_cap_by_date(start_supply, end_date, code)
        if cap is not None and not cap.empty and "시가총액" in cap.columns:
            mcap_eok = int(round(float(cap["시가총액"].iloc[-1]) / 1e8))
    except Exception as exc:
        print(f"[WARN] {code} 시가총액 조회 실패: {exc}", file=sys.stderr)

    # 수급강도 (%) = (외인+기관 20일 누적 순매수) / 시가총액 * 100
    intensity = ((fx_buy + inst_buy) / mcap_eok * 100.0) if mcap_eok > 0 else 0.0

    ema_txt = (
        f"EMA112 {round_krw(ema112):,}원 / EMA224 {round_krw(ema224):,}원 / EMA448 {round_krw(ema448):,}원"
        if (ema112 and ema224 and ema448)
        else "장기 이평 일부 구간 데이터 수집 중"
    )

    stock_record = {
        "code": code,
        "name": meta["name"],
        "market": meta["market"],
        "sector": meta["sector"],
        "pattern": meta["pattern"],
        "tech": meta["tech"],
        "mcap": mcap_eok,
        "ret20": round(ret20, 2),
        "fxRatio": round(fx_ratio, 2),
        "fxChg": round(fx_chg, 2),
        "fxBuy": round(fx_buy, 1),
        "instBuy": round(inst_buy, 1),
        "pension": round(pension, 1),
        "trust": round(trust, 1),
        "retail": round(retail, 1),
        "intensity": round(intensity, 3),
        "avgVal": int(round(avg_val_eok)),
        "basePrice": int(round(last_close)),
        "entry": f"{entry_low:,} ~ {entry_high:,}원",
        "stop": f"{stop_price:,}원 (기준 저가/이평 이탈)",
        "target": f"{t1:,}원(1차) / {t2:,}원(2차) / {t3:,}원(3차)",
        "spike300Count90d": spike_300_count,
    }

    analysis_record = {
        "verified": True,
        "entry": f"{entry_low:,} ~ {entry_high:,}원",
        "stop": f"{stop_price:,}원 (기준 저가/이평 이탈)",
        "t1": f"{t1:,}원 (단기 60일 고점 매물대)",
        "t2": f"{t2:,}원 (224일선/중기 저항)",
        "t3": f"{t3:,}원 (250일 고점 영역)",
        "srNote": (
            f"{end_date[:4]}-{end_date[4:6]}-{end_date[6:8]} 실제 종가 {int(round(last_close)):,}원 기준 · "
            f"{ema_txt} · 최근 90일 거래량 300%↑ 매집봉 {spike_300_count}회"
        ),
        "supplySummary": (
            f"20영업일 누적: 외인({fx_buy:+.1f}억)·기관({inst_buy:+.1f}억)·연기금({pension:+.1f}억)·"
            f"투신({trust:+.1f}억) vs 개인({retail:+.1f}억). 외인지분 {fx_ratio:.2f}%({fx_chg:+.2f}%p)."
        ),
    }

    return {"stock": stock_record, "analysis": analysis_record}


def main() -> int:
    now_kst = datetime.now(KST)
    last_biz = get_last_business_date(now_kst)
    if not last_biz:
        print("[INFO] 최근 거래일 확인 불가(휴장/네트워크 오류). 기존 data/latest_data.json을 보존합니다.")
        return 0

    existing = load_existing()
    prev_stocks: Dict[str, Any] = existing.get("stocks", {}) if isinstance(existing, dict) else {}
    prev_analysis: Dict[str, Any] = existing.get("analysis", {}) if isinstance(existing, dict) else {}

    new_stocks: Dict[str, Any] = {}
    new_analysis: Dict[str, Any] = {}

    for meta in TARGET_TICKERS:
        code = meta["code"]
        try:
            result = analyze_ticker(meta, last_biz)
        except Exception as exc:
            print(f"[WARN] {code} 수집 예외: {exc}", file=sys.stderr)
            result = None

        if result is not None:
            merged_stock = dict(prev_stocks.get(code, {}))
            merged_stock.update(result["stock"])
            new_stocks[code] = merged_stock

            merged_an = dict(prev_analysis.get(code, {}))
            merged_an.update(result["analysis"])
            new_analysis[code] = merged_an

    if not new_stocks:
        print("[INFO] 유효하게 수집된 종목 데이터가 없어 기존 data/latest_data.json을 보존합니다.")
        return 0

    # 수급강도 순위 부여
    ranked = sorted(new_stocks.values(), key=lambda s: float(s.get("intensity", 0.0)), reverse=True)
    for idx, rec in enumerate(ranked, start=1):
        rec["rank"] = idx

    # 기존 내장 필드가 있는 경우 보존하며 병합
    final_stocks = dict(prev_stocks)
    final_stocks.update(new_stocks)
    final_analysis = dict(prev_analysis)
    final_analysis.update(new_analysis)

    payload = {
        "asOfDate": f"{last_biz[:4]}-{last_biz[4:6]}-{last_biz[6:8]} (20영업일)",
        "todayDate": now_kst.strftime("%Y-%m-%d"),
        "updatedAt": now_kst.strftime("%Y-%m-%d %H:%M KST"),
        "stocks": final_stocks,
        "analysis": final_analysis,
    }
    if "events" in existing and isinstance(existing["events"], dict):
        payload["events"] = existing["events"]

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT_PATH.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print(f"[OK] {OUTPUT_PATH} 저장 완료 ({len(new_stocks)}종목, 기준일 {last_biz})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
