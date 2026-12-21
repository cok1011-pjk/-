================================================================
주식 캘린더 & 단테 스크리너 v2 (KIS Open API 연동판)
3분 설치 안내서
================================================================

1. 압축 풀기
   - stock_calendar_screener_kis_v2.zip의 압축을 풉니다.
   - 포함 파일:
     * update_all.py  (KIS Open API + 3채널 YouTube + 100점 스코어링 + 기준봉 손절가 엔진)
     * index.html     (달력 기본 첫 화면, 종목 상세 모달, 단독 더블클릭 실행 가능)
     * requirements.txt
     * .gitignore     (data/.kis_token.json 제외)
     * .github/workflows/update_data.yml
     * data/latest_data.json
     * data/supply_history.json

2. GitHub 저장소 업로드 (1분)
   - 기존 파일 위에 덮어쓰기 업로드(또는 git push)합니다.
   - `.github/workflows/update_data.yml` 숨김 폴더 구조가 유지되어야 합니다.

3. GitHub Secrets 등록 (1분)
   - [Settings] → [Secrets and variables] → [Actions] → [New repository secret]
     * KIS_APP_KEY      : 한국투자증권 APP KEY
     * KIS_APP_SECRET   : 한국투자증권 APP SECRET
     * (선택) DART_API_KEY : OpenDART 인증키

4. 첫 수동 실행 (30초)
   - [Actions] 탭 → [Update Stock Calendar & KIS Supply Data] → [Run workflow]
   - 완료되면 `data/latest_data.json`과 `data/supply_history.json`이 자동 커밋됩니다.

5. v2 주요 업그레이드 사항
   - YouTube RSS 3채널 자동 수집 및 종목 매칭:
     * 삼프로TV (UChlv4GSd7OQl3js-jkLOnFA)
     * 주식단테 (UC6ij59Gy_HnqO4pFu9A_zgQ)
     * 이진우의 손에 잡히는 경제 (UCiYbaVEODktcsh09454Grow)
   - 100점 만점 종합 스코어링:
     * 수급(30) + 뉴스·일정(20) + 영상 모멘텀(15) + 단테 기법 차트(35) = 100점
     * 70점 이상 & 제외 경고 없음 → '진입 가능(타점 추천)'
     * 70점 미만 또는 제외 경고(설거지 경고·중대 악재·대량거래 장대음봉 등) → '관망'
     * 미확인(null) 항목은 가짜 점수를 채우지 않고 0점/미확인 표시 + 유효 가중치 기준 병기
   - 기준봉 손절가 자동 산출:
     * 직전 20봉 평균 대비 거래량 200%↑ & 양봉 몸통 3%↑ (300%↑ 우선) 기준봉을 자동 탐지
     * 손절가는 기준봉의 시가(저가 참고치 병기) 이탈 기준으로 제시하며 `기준봉(MM/DD) 시가 이탈`로 명시
     * 기준봉 미확인 시에는 가짜 가격 대신 `기준봉 확인필요`(박스 하단 저가 참고)로 표시
   - 달력 기본(Calendar-First) UI:
     * 첫 화면 상단에 '오늘 매수 가능 종목(70점↑)' 요약 카드 표시
     * 날짜 클릭 시 ① 진입 가능 종목 / ② 관망 종목으로 자동 분리
     * 종목 클릭 시 상세 모달(100점 점수 바, 매물대 1·2·3차 목표가, 기준봉 손절가, 단테 기법 해설, 네이버 실차트, 뉴스 영향·방향, 유튜브 언급) 표시

6. 안내 및 보안 주의
   - GitHub Actions 무료 티어의 5분 cron(`*/5 0-6 * * 1-5`)은 서버 혼잡도에 따라 실제 실행에 수 분~십수 분 대기 지연이 있을 수 있습니다.
   - `data/.kis_token.json`과 `KIS_APP_KEY`, `KIS_APP_SECRET`은 절대 코드·공개 저장소·채팅방에 올리지 마세요.
