#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
종목검색기 클라우드 자동 갱신 스크립트 (v3)
- pykrx로 일봉 OHLCV(~480거래일) + 20영업일 수급·외인지분율·시가총액을 수집합니다.
- 해외 IP(GitHub Actions) 등에서 수급·외인지분·시총 조회가 실패하거나 빈 값(0)이면
  절대 0.0으로 덮어쓰지 않고 기존 data/latest_data.json 값을 그대로 보존합니다.
- OHLCV 실데이터로 단테 세력 판별 5가지 체크리스트(forcesChecks)를 자동 계산합니다.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np

try:
    from pykrx import stock as krx
except ImportError:
    print("[ERROR] pykrx가 설치되어 있지 않습니다. pip install -r requirements.txt", file=sys.stderr)
    sys.exit(1)

KST = timezone(timedelta(hours=9))
OUTPUT_PATH = Path("data/latest_data.json")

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
                data = json.load(f)
                return data if isinstance(data, dict) else {}
        except Exception as exc:
            print(f"[WARN] 기존 {OUTPUT_PATH} 로드 실패: {exc}", file=sys.stderr)
    return {}


def get_last_business_date(now_kst: datetime) -> Optional[str]:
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
    low80_series = low.tail(80)
    high80_series = high.tail(80)
    box_low = float(low80_series.min())
    box_high = float(high80_series.max())
    box_amp = ((box_high - box_low) / box_low * 100.0) if box_low > 0 else 0.0

    # 최근 15거래일 내 하단 지지 근접(하단 +3% 이내) 후 복귀 여부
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


def analyze_ticker(
    meta: Dict[str, str],
    end_date: str,
    prev_stock: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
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

    # --- 수급·외인지분·시총: 빈 값/예외 시 절대 0.0으로 덮어쓰지 않음 ---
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

    # 수급강도는 실제 수급 + 시총이 모두 정상일 때만 재계산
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

    # 수급 요약 텍스트는 실제 수급/지분율이 수집된 경우에만 갱신 (0.0 문자열 방지)
    if got_supply:
        exh_txt = (
            f" 외인지분 {fx_ratio:.2f}%({fx_chg:+.2f}%p)."
            if got_exh
            else ""
        )
        analysis_record["supplySummary"] = (
            f"20영업일 누적: 외인({fx_buy:+.1f}억)·기관({inst_buy:+.1f}억)·연기금({pension:+.1f}억)·"
            f"투신({trust:+.1f}억) vs 개인({retail:+.1f}억).{exh_txt}"
        )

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
            result = analyze_ticker(meta, last_biz, prev_stocks.get(code, {}))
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

    # 모든 종목의 intensity가 정상(>0 or !=0)인 경우에만 순위 재계산
    if all(float(s.get("intensity", 0.0) or 0.0) != 0.0 for s in new_stocks.values()):
        ranked = sorted(new_stocks.values(), key=lambda s: float(s.get("intensity", 0.0)), reverse=True)
        for idx, rec in enumerate(ranked, start=1):
            rec["rank"] = idx

    final_stocks = dict(prev_stocks)
    final_stocks.update(new_stocks)
    final_analysis = dict(prev_analysis)
    final_analysis.update(new_analysis)

    payload: Dict[str, Any] = {
        "asOfDate": f"{last_biz[:4]}-{last_biz[4:6]}-{last_biz[6:8]} (일봉 기준)",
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
