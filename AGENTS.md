# Huong dan cho coding agent

## Khoi tao va khoi phuc ngu canh

Thuc hien khi bat dau phien moi hoac sau khi ngu canh bi rut gon:

1. Doc yeu cau hien tai, thong tin ban giao/checkpoint neu co va file huong dan nay. Khong gia dinh rang cong viec hoac kiem thu truoc do da hoan thanh neu chua co ket qua xac nhan.
2. Kiem tra `git status --short --branch`; doc diff lien quan truoc khi sua va giu nguyen thay doi co san cua nguoi dung.
3. Liet ke tai lieu Markdown va huong dan trong repo. Doc `README.md`, `AI_PIPELINES.md`, `docs/web-concept-and-flow.md`, `.github/copilot-instructions.md` va cac huong dan ap dung. Voi frontend, doc them `frontend/AGENTS.md` va tai lieu Next.js lien quan truoc khi sua code. Cac tai lieu tham khao theo chuyen de can duoc doc khi cong viec lien quan.
4. Khao sat source, test va pattern lien quan truoc khi thuc hien. Neu tai lieu khac source, kiem tra source va test thay vi gia dinh tai lieu con moi.
5. Kiem tra `docker compose ps` truoc khi dung Docker; khong tu y khoi dong lai, rebuild hoac dung stack dang duoc su dung. Khi can test, chay trong Docker theo huong dan ben duoi.
6. Bao cao ro pham vi da doc, ket qua kiem tra va viec chua xac minh; khong khang dinh da doc hoac da test neu chua thuc hien.

## Quy trinh moi lan lam viec

1. Thuc hien quy trinh khoi tao ngu canh o tren.
2. Sua dung pham vi, cap nhat migration/tai lieu lien quan neu can, sau do chay cac lenh kiem tra phu hop o ben duoi.
3. Kiem tra diff cuoi cung va bao cao ro file da sua, lenh da chay, ket qua va viec chua the xac minh.

## Cau truc repo

- `frontend/`: Next.js App Router. Route/page nam trong `src/app/`, UI dung lai nam trong `src/components/`, logic va API client nam trong `src/lib/`, ngon ngu nam trong `src/i18n/`, theme nam trong `src/theme/`, test nam trong `tests/`.
- `backend/`: FastAPI. Route nam trong `app/api/routes/`, schema trong `app/schemas/`, ORM model trong `app/models/`, nghiep vu trong `app/services/`, cau hinh va tien ich he thong trong `app/core/`, test trong `tests/`.
- `backend/alembic/versions/`: migration PostgreSQL. Thay doi schema can co migration Alembic; xem cac migration gan nhat de theo dung quy uoc.
- `docker-compose.yml`: stack local gom PostgreSQL, backend va frontend; profile `test` dung PostgreSQL tam rieng cho backend test.
- `scripts/run.sh`: chay local khong dung Docker; script doc `.env`, chay migration roi khoi dong backend va frontend.
- `README.md`: huong dan day du ve setup, chay app, test va deploy.

Frontend co them quy tac Next.js trong [`frontend/AGENTS.md`](frontend/AGENTS.md). Doc tai lieu Next.js dang cai trong `frontend/node_modules/next/dist/docs/` khi sua API hoac convention Next.js.

## Chay va kiem tra

Khi can kiem thu, chay test bang Docker. Truoc khi chay backend test, dam bao test database khong duoc su dung boi phien khac; test co the xoa va tao lai bang. Neu moi truong dung chung, dung Compose project rieng voi ten duy nhat thay cho project dang chay.

```sh
# Chay stack local (frontend: http://localhost:3003, backend: http://localhost:8008)
# Chi chay khi can va sau khi kiem tra stack hien co
docker compose up --build -d
docker compose ps
curl -fsS http://localhost:8008/health

# Backend tests: thay ten project bang ten duy nhat chua duoc su dung
docker compose -p braveactive-test-session --profile test run --build --rm backend-tests

# Frontend unit tests: can image frontend da build
docker run --rm --network none --entrypoint sh -v "$PWD/frontend:/workspace:ro" -w /workspace braveactive-local-frontend -c 'node --test tests/*.test.mjs'
```

Sau backend test, chi dung `docker compose -p braveactive-test-session --profile test down` neu da xac nhan project do la project rieng vua tao; khong dung `-v`. Khong tro `TEST_DATABASE_URL` vao database ung dung hoac production. Neu chua co image frontend, build image truoc khi test ma khong khoi dong lai stack dang chay.

Neu can chay khong Docker, xem README de cai dependencies va cau hinh `.env`, sau do dung `bash scripts/run.sh`. Khong tu tao them lenh lint/format: `frontend/package.json` hien khong khai bao script lint hoac test tong quat; dung cac lenh test da co.

Khong dung `docker compose down -v` neu chua duoc yeu cau ro rang vi lenh nay xoa ca volume du lieu app.

## Quy uoc code

- Doc file ke ben va tai lieu hien co truoc; giu nguyen kien truc, ten goi, dinh dang va pattern cua phan code dang sua. Tranh tao abstraction hoac dependency moi neu khong can thiet.
- Frontend: TypeScript strict, alias `@/*` tro toi `frontend/src/*`. Theo dung pattern App Router va component hien co; neu sua noi dung hien thi, cap nhat day du cac ban dich `en`, `ja`, `vi` trong `frontend/src/i18n/messages/`.
- Backend: theo pattern FastAPI/SQLAlchemy async dang co; giu ranh gioi route, schema, service va model. Thay doi database phai cap nhat model va migration Alembic tuong ung.
- Khong sua file build/generated, dependency cai dat (`node_modules`, `.venv`, `.next`) hoac log de thay cho source.
- Khong doc, in, commit hoac dua secret vao code. Dung `.env.example` de tham khao; `.env` la cau hinh rieng.
- Khi sua behavior, them hoac cap nhat test phu hop. Chi ket luan test/build thanh cong neu da chay lenh va thay ket qua thanh cong.
