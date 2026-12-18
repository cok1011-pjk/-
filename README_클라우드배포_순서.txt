종목검색기 클라우드 배포 순서 (딱 5단계 — 파일 이름 바꿀 필요 없음!)
====================================================================

이 ZIP 안의 파일들은 이미 index.html 등 클라우드 배포 규격에 맞게 완성되어 있습니다.
별도로 파일 이름을 변경하거나 덮어쓸 필요 없이 그대로 업로드하면 됩니다.

1. GitHub 새 저장소(Repository) 만들기
   - GitHub 로그인 → New repository → 이름 입력(예: stock-screener) → Create repository

2. 압축 푼 전체 파일을 GitHub에 그대로 업로드
   - Upload files 클릭 → index.html, update_all.py, requirements.txt, vercel.json,
     manifest.json, .gitignore, data/, .github/ 폴더 전체를 드래그&드롭 → Commit changes
   - (.github/workflows/update_data.yml 숨김 폴더가 빠지지 않도록 주의)

3. GitHub Actions 자동 갱신 권한 켜기
   - 저장소 Settings → Actions → General → Workflow permissions
   - "Read and write permissions" 선택 → Save

4. 첫 수급 데이터 수동 1회 실행
   - Actions 탭 → "Update Stock Supply & Chart Data" → Run workflow 클릭
   - 성공하면 data/latest_data.json 파일이 자동 생성됩니다.
   - 이후 한국시간 평일 오후 5시 05분마다 자동 실행됩니다.

5. Vercel에 연결해 웹사이트/앱으로 열기
   - Vercel 로그인 → Add New Project → 방금 만든 GitHub 저장소 선택 → Deploy
   - 완료된 주소(https://....vercel.app)를 스마트폰 브라우저에서 열고
     "홈 화면에 추가"를 누르면 앱(PWA)처럼 바로 사용할 수 있습니다.
