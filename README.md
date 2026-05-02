# Travel Mood Map

An Angular static web app for turning vacation photos into a mood-based gallery. It is designed for nature and art travel photos, with filters for moods like calm, awe, playful, reflective, textured, and surreal.

## Features

- Standalone Angular app with no backend required
- Typed `PhotoItem` data model inside `src/app/app.ts`
- Mood filter chips with live counts
- Responsive gallery cards and detail panel
- Light/dark theme toggle without local storage
- Sample photo data that can be replaced with real trip photos

## Replace the sample photos

1. Add your images to `src/assets/photos/`.
2. Update each `src` field in `src/app/app.ts`, for example:

   ```ts
   src: 'assets/photos/misty-trail.jpg'
   ```

3. Edit the title, location, date, moods, colors, and caption metadata.

## Development

Install dependencies:

```bash
npm install
```

Run locally:

```bash
npm start
```

Build:

```bash
npm run build
```

## GitHub Pages note

If you host this under a repository path, build with a base href:

```bash
npm run build -- --base-href /vacation-photo-mood-map/
```
