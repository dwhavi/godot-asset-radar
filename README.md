# Godot Asset Radar

Godot Asset Store에서 최근 등록된 에셋을 찾는 비공식 카탈로그입니다. [공식 스토어 API](https://store.godotengine.org/api/v1/openapi.json)에서 공개된 목록 정보만 사용합니다.

- 에셋 이름, 제작자, 태그, 스토어 표시 가격과 라이선스, 확인한 Godot 버전 범위를 보여줍니다. 버전이 미확인이면 원본에서 확인하세요.
- 에셋 파일, 다운로드 주소, 설명, 이미지와 구매 정보는 저장하지 않습니다. 무료 표시가 상업적 이용 허가를 뜻하지 않습니다. 라이선스와 최신 가격은 사용 전에 [공식 스토어](https://store.godotengine.org/)에서 확인하세요. [스토어 이용약관](https://store.godotengine.org/terms/).

## 자동 갱신

- `Sync catalog and deploy Pages`: 매일 오전 6:17 KST에 실행을 요청합니다. GitHub 스케줄은 지연될 수 있습니다. `main`의 검증된 결과만 Pages에 배포합니다.
- 처음에는 전체 목록과 등록순을 확인합니다. 이후 등록순과 수정순에서 직전 경계를 찾고 한 페이지 더 읽습니다. 주 1회 전체 목록을 대조하며, 연속 두 번 누락되고 원본 상세가 404인 항목만 목록에서 제거합니다.
- 상세와 릴리스는 실행당 최대 12건씩 보강합니다. 파일이 처음 등록된 날은 신규 알림으로 세지 않습니다. 보강으로 새 버전 정보가 생기면 변경으로 집계합니다.
- 데이터 파일의 내용이 바뀔 때만 해당 파일이 커밋됩니다. Pages의 `data/status.json`은 각 성공한 실행의 상태이며 Git에 넣지 않습니다. `sync/state.json`은 실행 상태이고 사이트에는 게시하지 않습니다.
- API가 실패하거나 목록이 불완전하면 정상본을 덮어쓰지 않습니다. Actions에서 실패 로그를 확인하고 `Run workflow`로 다시 시도하세요. 저장된 경계를 찾을 수 없으면 `full` 옵션을 체크하세요. API 제한 메시지가 나오면 즉시 반복 실행하지 마세요.

## 로컬 확인

```sh
python3 -m unittest discover -s tests -v
python3 scripts/sync_store.py
python3 scripts/validate_catalog.py
python3 -m http.server 8000 --directory docs
```

브라우저에서 `http://localhost:8000`을 엽니다. API 수집에 개인 토큰이 필요하지 않습니다. 로컬에서 수정한 상태/카탈로그 파일은 별도 검토 없이 커밋하지 마세요.

1차는 최신 목록과 페이지 넘기기까지입니다. 검색·필터, 레거시 Asset Library, 외부 알림은 포함하지 않습니다.
