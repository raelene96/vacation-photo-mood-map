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

-- ===========================================================================
-- Accounts
-- ===========================================================================

-- Small images that belong in the database: icons, shop logos, product photos and
-- reel covers. Each one is re-encoded, so no metadata survives.
CREATE TABLE IF NOT EXISTS images (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    data        bytea NOT NULL,
    mime        text NOT NULL,
    embedding   vector(512),            -- CLIP, only where something compares it
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS users (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    role               text NOT NULL CHECK (role IN ('nft', 'craft', 'influencer', 'regular', 'admin')),
    email              text,
    password_hash      text,             -- argon2id
    wallet             text UNIQUE,      -- Solana address, NFT accounts only
    wallet_name        text,             -- as reported by the browser
    workspace_id       uuid NOT NULL REFERENCES workspaces(id),
    icon_id            uuid REFERENCES images(id) ON DELETE SET NULL,
    icon_source        text NOT NULL DEFAULT 'default',
    terms_version      text NOT NULL,
    terms_accepted_at  timestamptz NOT NULL DEFAULT now(),
    email_verified_at  timestamptz,
    disabled_at        timestamptz,
    created_at         timestamptz NOT NULL DEFAULT now(),
    CHECK ((role = 'nft' AND wallet IS NOT NULL) OR (email IS NOT NULL AND password_hash IS NOT NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS users_email_idx ON users (lower(email));
CREATE UNIQUE INDEX IF NOT EXISTS users_one_admin_idx ON users (role) WHERE role = 'admin';
CREATE INDEX IF NOT EXISTS users_workspace_idx ON users (workspace_id);

-- Only a hash of each session token is stored, and it is checked on every request.
CREATE TABLE IF NOT EXISTS sessions (
    token_hash    text PRIMARY KEY,
    user_id       uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at    timestamptz NOT NULL DEFAULT now(),
    last_seen_at  timestamptz NOT NULL DEFAULT now(),
    expires_at    timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS sessions_user_idx ON sessions (user_id);

-- One-time links for confirming an email or resetting a password.
CREATE TABLE IF NOT EXISTS email_tokens (
    token_hash  text PRIMARY KEY,
    user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    purpose     text NOT NULL CHECK (purpose IN ('verify', 'reset')),
    expires_at  timestamptz NOT NULL
);

-- One-time messages a wallet signs to prove who owns it.
CREATE TABLE IF NOT EXISTS wallet_nonces (
    nonce       text PRIMARY KEY,
    wallet      text NOT NULL,
    message     text NOT NULL,
    expires_at  timestamptz NOT NULL
);

-- Counts recent actions for rate limits. Kept apart from the things it counts, so
-- deleting a link doesn't give the allowance back.
CREATE TABLE IF NOT EXISTS rate_events (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    bucket      text NOT NULL,
    key         text NOT NULL,           -- user ID, or a keyed hash of an IP address
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS rate_events_idx ON rate_events (bucket, key, created_at);

-- Values are encrypted with a key derived from SECRET_KEY.
CREATE TABLE IF NOT EXISTS site_settings (
    key         text PRIMARY KEY,
    value       text NOT NULL,
    updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS user_secrets (
    user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    key         text NOT NULL,
    value       text NOT NULL,
    updated_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, key)
);

CREATE TABLE IF NOT EXISTS job_runs (
    name    text PRIMARY KEY,
    ran_at  timestamptz NOT NULL,
    ok      boolean NOT NULL,
    result  text NOT NULL
);

CREATE TABLE IF NOT EXISTS admin_log (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    action      text NOT NULL,
    target      text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- ===========================================================================
-- Garden tasks and Solana payments (NFT accounts)
-- ===========================================================================

CREATE TABLE IF NOT EXISTS chores (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    poster_id        uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind             text NOT NULL CHECK (kind IN ('water', 'fertilize', 'trim', 'spray')),
    title            text NOT NULL,
    area             text NOT NULL,          -- a rough area, shown to everyone
    instructions     text NOT NULL,          -- shown to everyone
    private_notes    text NOT NULL,          -- address or gate code, only for the chosen helper
    status           text NOT NULL DEFAULT 'open'
                     CHECK (status IN ('open', 'assigned', 'done', 'paid', 'cancelled')),
    accepted_bid_id  uuid,
    created_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS chores_status_idx ON chores (status, created_at DESC);

-- 1 SOL is 1,000,000,000 lamports. Bids run from 0.0025 to 1 SOL in steps of 0.0025.
CREATE TABLE IF NOT EXISTS bids (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    chore_id    uuid NOT NULL REFERENCES chores(id) ON DELETE CASCADE,
    bidder_id   uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    lamports    bigint NOT NULL
                CHECK (lamports BETWEEN 2500000 AND 1000000000 AND lamports % 2500000 = 0),
    message     text NOT NULL DEFAULT '',
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (chore_id, bidder_id)
);

CREATE TABLE IF NOT EXISTS sol_payments (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    chore_id           uuid REFERENCES chores(id) ON DELETE SET NULL,
    network            text NOT NULL,
    payer_wallet       text NOT NULL,
    payee_wallet       text NOT NULL,
    lamports           bigint NOT NULL,
    reference          text NOT NULL UNIQUE,  -- a one-off address in the transfer, used to find it
    last_block_height  bigint NOT NULL,       -- the transfer can't land after this
    status             text NOT NULL DEFAULT 'pending'
                       CHECK (status IN ('pending', 'submitted', 'confirmed', 'failed', 'expired')),
    signature          text UNIQUE,
    slot               bigint,
    fee_lamports       bigint,
    error_code         text,
    error_message      text,
    created_at         timestamptz NOT NULL DEFAULT now(),
    confirmed_at       timestamptz
);
CREATE INDEX IF NOT EXISTS sol_payments_chore_idx ON sol_payments (chore_id, created_at DESC);
-- Two live payments for one task are impossible, even if two tabs press Pay together.
CREATE UNIQUE INDEX IF NOT EXISTS sol_payments_live_idx ON sol_payments (chore_id)
    WHERE status IN ('pending', 'submitted', 'confirmed');

-- ===========================================================================
-- Shops (craft accounts)
-- ===========================================================================

CREATE TABLE IF NOT EXISTS shops (
    user_id        uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    slug           text NOT NULL UNIQUE,
    business_name  text NOT NULL,
    address        text NOT NULL,
    social_url     text NOT NULL,
    owner_name     text NOT NULL,
    email          text NOT NULL,
    phone          text NOT NULL,
    provider       text CHECK (provider IN ('stripe', 'square')),
    test_mode      boolean NOT NULL DEFAULT true
);

CREATE TABLE IF NOT EXISTS products (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    shop_id         uuid NOT NULL REFERENCES shops(user_id) ON DELETE CASCADE,
    title           text NOT NULL,
    description     text NOT NULL,
    price_cents     integer NOT NULL CHECK (price_cents BETWEEN 100 AND 5000000),
    shipping_cents  integer NOT NULL CHECK (shipping_cents BETWEEN 0 AND 500000),
    stock           integer NOT NULL CHECK (stock >= 0),
    image_id        uuid NOT NULL REFERENCES images(id),
    listed          boolean NOT NULL DEFAULT true,
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS products_shop_idx ON products (shop_id, created_at DESC);

CREATE TABLE IF NOT EXISTS orders (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    number            bigint GENERATED ALWAYS AS IDENTITY (START WITH 1001) UNIQUE,
    shop_id           uuid NOT NULL REFERENCES shops(user_id),
    buyer_id          uuid REFERENCES users(id) ON DELETE SET NULL,
    product_id        uuid REFERENCES products(id) ON DELETE SET NULL,
    title             text NOT NULL,          -- copied, so later edits don't change an invoice
    image_id          uuid NOT NULL REFERENCES images(id),
    price_cents       integer NOT NULL,
    shipping_cents    integer NOT NULL,
    provider          text NOT NULL,
    status            text NOT NULL DEFAULT 'pending' CHECK (status IN
                      ('pending', 'cancelled', 'paid', 'shipped', 'delivered', 'received', 'refunding', 'refunded')),
    checkout_ref      text UNIQUE,            -- Stripe session or Square order
    payment_ref       text,
    refund_ref        text,
    refund_reason     text,
    refund_error      text,
    ship_to           text,                   -- encrypted
    carrier           text,
    tracking_number   text,
    proof_image_id    uuid REFERENCES images(id) ON DELETE SET NULL,
    tracking_status   text,
    created_at        timestamptz NOT NULL DEFAULT now(),
    paid_at           timestamptz,
    ship_by           timestamptz,            -- 7 days after payment
    shipped_at        timestamptz,
    delivered_at      timestamptz,
    dispute_deadline  timestamptz,            -- 5 days after delivery
    received_at       timestamptz,
    refunded_at       timestamptz
);
CREATE INDEX IF NOT EXISTS orders_shop_idx ON orders (shop_id, created_at DESC);
CREATE INDEX IF NOT EXISTS orders_buyer_idx ON orders (buyer_id, created_at DESC);
CREATE INDEX IF NOT EXISTS orders_status_idx ON orders (status);

CREATE TABLE IF NOT EXISTS tickets (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    order_id     uuid NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    reason       text NOT NULL,
    status       text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'approved', 'declined')),
    reply        text NOT NULL DEFAULT '',
    decided_by   text,                        -- 'shop' or 'admin'
    created_at   timestamptz NOT NULL DEFAULT now(),
    decided_at   timestamptz
);
CREATE UNIQUE INDEX IF NOT EXISTS tickets_open_idx ON tickets (order_id) WHERE status = 'open';

-- Everything that happened to a payment, for both SOL and card payments.
CREATE TABLE IF NOT EXISTS payment_log (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind        text NOT NULL CHECK (kind IN ('sol', 'order')),
    payment_id  uuid NOT NULL,
    event       text NOT NULL,
    detail      text NOT NULL DEFAULT '',
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS payment_log_idx ON payment_log (payment_id, id);

-- ===========================================================================
-- Social pages and reels (influencer accounts)
-- ===========================================================================

CREATE TABLE IF NOT EXISTS socials (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id      uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    platform     text NOT NULL,
    url          text NOT NULL,
    title        text NOT NULL,
    description  text NOT NULL DEFAULT '',
    image_id     uuid REFERENCES images(id) ON DELETE SET NULL,
    status       text NOT NULL DEFAULT 'loading' CHECK (status IN ('loading', 'ready', 'limited')),
    note         text NOT NULL DEFAULT '',
    position     integer NOT NULL DEFAULT 0,
    checked_at   timestamptz,
    UNIQUE (user_id, url)
);

CREATE TABLE IF NOT EXISTS reels (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    social_id   uuid NOT NULL REFERENCES socials(id) ON DELETE CASCADE,
    platform    text NOT NULL,
    url         text NOT NULL,
    title       text NOT NULL,
    image_id    uuid REFERENCES images(id) ON DELETE SET NULL,
    manual      boolean NOT NULL DEFAULT false,
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, url)
);

-- ===========================================================================
-- Money, car and sustainable lists (regular accounts)
-- ===========================================================================

CREATE TABLE IF NOT EXISTS todos (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title       text NOT NULL,
    due         text NOT NULL DEFAULT '',
    done        boolean NOT NULL DEFAULT false,
    created_at  timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS todos_user_idx ON todos (user_id);

CREATE TABLE IF NOT EXISTS money_sites (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name        text NOT NULL,
    url         text NOT NULL,
    note        text NOT NULL DEFAULT '',
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS money_sites_user_idx ON money_sites (user_id);

CREATE TABLE IF NOT EXISTS vehicles (
    id                       uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id                  uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    make                     text NOT NULL,
    model                    text NOT NULL,
    year                     integer NOT NULL CHECK (year BETWEEN 1900 AND 2100),
    registration_due         date,
    registration_cost_cents  integer CHECK (registration_cost_cents >= 0),
    created_at               timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS vehicles_user_idx ON vehicles (user_id);
CREATE INDEX IF NOT EXISTS vehicles_model_idx ON vehicles (lower(make), lower(model));

CREATE TABLE IF NOT EXISTS vehicle_issues (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    vehicle_id  uuid NOT NULL REFERENCES vehicles(id) ON DELETE CASCADE,
    problem     text NOT NULL,
    solution    text NOT NULL DEFAULT '',
    cost_cents  integer CHECK (cost_cents >= 0),
    keywords    text[] NOT NULL DEFAULT '{}',  -- the only words other people ever see
    shared      boolean NOT NULL DEFAULT false,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS vehicle_issues_idx ON vehicle_issues (vehicle_id);

CREATE TABLE IF NOT EXISTS eco_resources (
    id       uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    kind     text NOT NULL CHECK (kind IN ('material', 'service', 'transit')),
    states   text[] NOT NULL,           -- two-letter codes; empty means the whole U.S.
    name     text NOT NULL,
    detail   text NOT NULL,
    url      text NOT NULL,
    UNIQUE (kind, name)
);
CREATE TABLE IF NOT EXISTS eco_saved (
    user_id      uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    resource_id  uuid NOT NULL REFERENCES eco_resources(id) ON DELETE CASCADE,
    PRIMARY KEY (user_id, resource_id)
);

-- ===========================================================================
-- Pets and link history
-- ===========================================================================

CREATE TABLE IF NOT EXISTS pets (
    user_id     uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    body        text NOT NULL CHECK (body IN ('round', 'limbed')),
    model       bytea NOT NULL,         -- glTF binary built by app/pets.py
    version     text NOT NULL,          -- changes whenever the icon does
    hidden      boolean NOT NULL DEFAULT false,
    toured_at   timestamptz
);

-- Which version of the shapes in app/pets.py a pet was built with, so old ones can be remade.
ALTER TABLE pets ADD COLUMN IF NOT EXISTS shapes text NOT NULL DEFAULT '1';

-- Shared links a signed-in person opened. The owner of a link never sees this.
CREATE TABLE IF NOT EXISTS link_history (
    user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    slug        text NOT NULL,
    category    text NOT NULL CHECK (category IN ('nft', 'craft', 'influencer', 'regular')),
    kind        text NOT NULL CHECK (kind IN ('album', 'shop')),
    title       text NOT NULL,
    visited_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, kind, slug)
);
