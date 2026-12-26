# Travel Mood Map

An Angular web app for turning vacation photos into a mood-based gallery. With the Python API in `backend/`, you can add your own photos, share a privacy-checked album, and sign in to use garden tasks, craft shops, influencer pages, personal lists and a 3D pet. Without it, you see a gallery of sample photos.

- [How it works](docs/DESIGN.md)
- [Put it online with Ubuntu and Cloudflare](docs/DEPLOY.md)
- [Set up or move the database](docs/DATABASE.md)

## Features

- Mood filters with live counts, a detail panel, and light and dark themes
- Photo uploads (JPG, PNG, WebP, HEIC) that replace the sample gallery
- Moods assigned by comparing CLIP embeddings with pgvector
- Share links that leave out photos with people, buildings, known places or readable text, unless an influencer chooses to include one
- Recommended parks, museums, libraries and landmarks near you, gathered from photos without showing them
- Several shared albums at once, each with its own link that opens on any computer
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

To use the admin page, run `python -m app.set_admin you@example.com` in `backend` and press Enter for a random password.

## How sharing protects your photos

1. Each upload is rebuilt from its pixels, which removes GPS, camera details and other metadata. File names aren't kept. If you tick **Find public places near my photos**, the GPS position is used once first, as described below.
2. The API stores that copy privately and checks it for faces, people, vehicles and street signs, buildings and known places, and readable text.
3. You review the photos that passed and untick any you want to keep private. The API refuses to share a photo that was flagged, except for influencers, who see each warning and tick the ones they want to include.
4. Only the photos you approve go to BasePic, under neutral names such as `photo-1.jpg`.
5. Anyone with the link sees those photos, titles and moods, and nothing about the ones left out.

**The check can miss things.** Look at every photo before you share it. In a test on 240 photos from the public COCO validation set, none of the 133 photos containing people passed. A visual review of the photos that did pass found no recognizable places, but that sample has few landmarks. The thresholds were tuned on the same photos, so expect worse results on your own. It also leaves out many harmless photos on purpose. A distinctive beach, mountain or room may still pass.

Stopping a link closes it right away and deletes its BasePic copies. A direct image address can keep working for about a minute, and it can't undo a copy someone already saved.

## How place suggestions work

1. Tick **Find public places near my photos** before you upload. It's off by default.
2. The API reads each photo's GPS position in memory, rounds it to about 1 km, and asks [Wikidata](https://www.wikidata.org/) for public places there. It lists the ones within 1.5 km of the photo. The position is then discarded, and the list of matching places is saved privately with your photo.
3. If a photo has no GPS position, the API compares its background with photos behind existing recommendations, using pgvector. A close match is offered as a possible place. You can also search by name.
4. You open a photo and choose which place to recommend. This works for photos left out of sharing too. The API saves a numeric fingerprint of the background, with the people it detects blurred out, to help match later photos. It skips this when people fill more than half the photo.
5. Someone nearby presses **Find places near me** and sees the place's name, type, map location, distance and website. They never see the photo, album, date, or how many people recommended it. Their position is rounded to about 1 km before it's sent, and isn't stored.

Suggestions disappear when you stop recommending a place or delete the photo, unless someone else recommends it too.

Only the kinds of places listed in `backend/app/places.py` can be suggested, so homes, schools and clinics are not offered. Things to know:

- It finds places where events happen, such as theatres and museums. It doesn't list events or dates.
- It measures distance from where you are now, not along a route.
- Opening hours, closures and safety aren't checked.
- Small local places may be missing from Wikidata.
- In a test on 52 photos of 9 landmarks, background matching got 31 right, 0 wrong, and left 21 unmatched. Some of those photos were near-duplicates, so expect worse results on yours.

## Host it

Follow [docs/DEPLOY.md](docs/DEPLOY.md). Python then serves the built site and the API from one address. The copy on GitHub Pages stays a sample-only gallery.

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
