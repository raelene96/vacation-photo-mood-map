CREATE EXTENSION IF NOT EXISTS vector;

-- An anonymous private album. Only a hash of its access token is stored.
CREATE TABLE IF NOT EXISTS workspaces (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    token_hash  text NOT NULL UNIQUE,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS photos (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id  uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    title         text NOT NULL,
    photo_type    text NOT NULL,
    moods         text[] NOT NULL,
    colors        text[] NOT NULL,
    reasons       text[] NOT NULL,          -- empty means the privacy check found nothing
    embedding     vector(512) NOT NULL,     -- CLIP ViT-B/32
    created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS photos_workspace_idx ON photos (workspace_id, created_at);

-- One CLIP text embedding per mood. Photos get the moods they sit closest to.
CREATE TABLE IF NOT EXISTS mood_anchors (
    mood       text PRIMARY KEY,
    embedding  vector(512) NOT NULL,
    baseline   real NOT NULL
);

CREATE TABLE IF NOT EXISTS shares (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    slug          text NOT NULL UNIQUE,
    workspace_id  uuid NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    mood          text NOT NULL,
    expires_at    timestamptz NOT NULL,
    revoked_at    timestamptz,
    created_at    timestamptz NOT NULL DEFAULT now()
);

-- A cleaned copy hosted on BasePic. Rows marked for removal stay until BasePic
-- confirms the deletion, so a failed delete can be retried.
CREATE TABLE IF NOT EXISTS shared_copies (
    basepic_id  text PRIMARY KEY,
    share_id    uuid REFERENCES shares(id) ON DELETE SET NULL,
    photo_id    uuid REFERENCES photos(id) ON DELETE SET NULL,
    position    integer NOT NULL,
    image_url   text NOT NULL,
    delete_key  text NOT NULL,
    remove      boolean NOT NULL DEFAULT false
);
CREATE INDEX IF NOT EXISTS shared_copies_share_idx ON shared_copies (share_id, position);

-- Public places from Wikidata. Nothing here comes from a user's photo.
CREATE TABLE IF NOT EXISTS places (
    id       text PRIMARY KEY,      -- Wikidata ID
    name     text NOT NULL,
    kind     text NOT NULL,
    lat      double precision NOT NULL,
    lon      double precision NOT NULL,
    website  text
);

-- Places that may match a photo. Other people only see a place once its owner
-- recommends it, and never see which photo or album it came from.
CREATE TABLE IF NOT EXISTS photo_places (
    photo_id     uuid NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    place_id     text NOT NULL REFERENCES places(id),
    recommended  boolean NOT NULL DEFAULT false,
    background   vector(512),       -- CLIP embedding with people blurred out, while recommended
    PRIMARY KEY (photo_id, place_id)
);
CREATE INDEX IF NOT EXISTS photo_places_recommended_idx ON photo_places (place_id) WHERE recommended;
