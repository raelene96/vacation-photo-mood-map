# Travel Mood Map

An Angular web app for turning vacation photos into a mood-based gallery. It works on its own as a static site with sample photos. With the Python API in `backend/`, you can add your own photos and share a privacy-checked version of your album.

## Features

- Mood filters with live counts, a detail panel, and light and dark themes
- Photo uploads (JPG, PNG, WebP, HEIC) that replace the sample gallery
- Moods assigned by comparing CLIP embeddings with pgvector
- Share links that leave out photos with people, buildings, known places or readable text
- Shared copies hosted by [BasePic](https://basepic.com/developers), with an expiry date and a way to stop sharing

## Run the gallery only

```bash
npm install
npm start
```

Open http://localhost:4200. Without the API running, you see the sample photos.

## Run it with uploads and sharing

You need Node, Python 3.12 or newer, and PostgreSQL with the pgvector extension.

1. Start the database:

   ```bash
   cd backend
   docker compose up -d
   ```

   To use your own PostgreSQL instead, set `DATABASE_URL`. An administrator may need to run `CREATE EXTENSION vector;` in that database once.

2. Start the API. The first start downloads about 650 MB of models, which then run on your computer:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   cp .env.example .env
   uvicorn app.server:app --port 8000 --env-file .env
   ```

3. In another terminal, run `npm install` and `npm start` from the project folder, then open http://localhost:4200.

Links made this way only open on your own computer, because the API is running there.

## How sharing protects your photos

1. Each upload is rebuilt from its pixels, which removes GPS, camera details and other metadata. File names aren't kept.
2. The API stores that copy privately and checks it for faces, people, vehicles and street signs, buildings and known places, and readable text.
3. You review the photos that passed and untick any you want to keep private. The API refuses to share a photo that was flagged.
4. Only the photos you approve go to BasePic, under neutral names such as `photo-1.jpg`.
5. Anyone with the link sees those photos, titles and moods, and nothing about the ones left out.

**The check can miss things.** Look at every photo before you share it. In a test on 240 photos from the public COCO validation set, none of the 133 photos containing people passed. A visual review of the photos that did pass found no recognizable places, but that sample has few landmarks. The thresholds were tuned on the same photos, so expect worse results on your own. It also leaves out many harmless photos on purpose. A distinctive beach, mountain or room may still pass.

Stopping a link closes it right away and deletes its BasePic copies. A direct image address can keep working for about a minute, and it can't undo a copy someone already saved.

## Before you host the API publicly

- Your album is tied to a private key in your browser. Clearing browser data loses access to it, so add accounts first.
- Add rate limits, since anyone could create albums.
- Use HTTPS, set `SECRET_KEY`, and add your site to `ALLOWED_ORIGINS`.
- Keep `PHOTO_DIR` on storage that survives restarts.
- Set `PRODUCTION_API_URL` in `src/app/config.ts`. While it is empty, the public site hides uploads and sharing.

GitHub Pages can host the Angular app, but not Python or PostgreSQL.

## Test

The API tests need PostgreSQL. They drop and recreate tables in a database named `moodmap_test`, or the one set in `TEST_DATABASE_URL`:

```bash
cd backend
pip install -r requirements-dev.txt
python -m pytest
```

## Change the sample photos

Edit the `samples` list in `src/app/app.ts`.

## GitHub Pages note

If you host this under a repository path, build with a base href:

```bash
npm run build -- --base-href /vacation-photo-mood-map/
```
