# 최저가 헌터 (Price-Hunter)

12개 쇼핑몰 바로 검색 + 에누리 실시간 최저가 비교 PWA.

- 정적 페이지: https://shyeon-l.github.io/Price-Hunter/ (GitHub Pages, `main` / root)
- 실시간 검색 서버(선택): Flask + Render. 같은 파일을 그대로 서빙하면서 `/api/*` 를 제공한다.

## 두 가지 동작 모드

| 모드 | 조건 | 동작 |
| --- | --- | --- |
| 비교표 모드 | GitHub Pages 처럼 API 가 없을 때 | `offers.json` + 직접 추가한 가격 메모로 비교표를 보여 준다. 검색 버튼은 "달에게 최저가 채우기 요청" 복사. |
| 실시간 모드 | 같은 오리진에 `/api/health` 가 있거나, 설정에서 백엔드 주소를 넣었을 때 | 에누리 모바일 검색을 그대로 긁어 추천순·최저가순·리뷰순으로 보여 주고, 상품을 누르면 몰별 배송비 포함 총액을 보여 준다. |

프론트엔드는 페이지를 열 때 `api/health` 를 한 번 찔러 보고 스스로 모드를 정한다.
GitHub Pages 에서도 헤더 오른쪽 배지(비교표 모드)를 눌러 Render 주소를 넣으면 실시간 모드로 전환된다(주소는 localStorage `ph_api_base` 에 저장).

## 파일

- `index.html` — 화면 (12개 몰 바로 검색, 비교표, 실시간 검색, 정렬, 단위가격, 상세 모달, 가격 메모)
- `offers.json` — 저장된 비교표 데이터 `{query, mall_id, mall_name, title, price, is_used, shipping, url, image?}`
- `app.py` — Flask 백엔드 (`/api/health`, `/api/presets`, `/api/search`, `/api/detail/<sku>`, `/api/img`)
- `requirements.txt`, `render.yaml` — Render 배포 설정
- `manifest.webmanifest`, `sw.js`, `icon-*.png` — PWA

## 로컬 실행

```bash
pip install -r requirements.txt
python app.py            # http://127.0.0.1:8000  (실시간 모드로 바로 동작)
```

## Render 무료 배포

1. https://render.com 가입 → GitHub 로그인 → **New +** → **Web Service**
2. 이 저장소(`Shyeon-L/Price-Hunter`) 선택
3. 값 확인
   - Language / Runtime: **Python 3**
   - Build Command: `pip install -r requirements.txt`
   - Start Command: `gunicorn app:app --bind 0.0.0.0:$PORT --workers 2 --timeout 30`
   - Instance Type: **Free**
   - Environment Variables: `PYTHON_VERSION=3.12.6`, `DATA_DIR=/tmp`
4. **Create Web Service** → `https://<이름>.onrender.com` 발급. 이 주소로 열면 바로 실시간 모드.
5. GitHub Pages 앱에서도 쓰려면 헤더의 모드 배지를 눌러 위 주소를 넣고 **연결 확인**.

`render.yaml`(Blueprint)로도 만들 수 있다: **New +** → **Blueprint** → 이 저장소 선택.

무료 인스턴스는 15분 미사용 시 잠들고, 첫 요청에 30~50초쯤 걸릴 수 있다. 캐시는 `/tmp` 에 두므로 재시작하면 비워진다.
