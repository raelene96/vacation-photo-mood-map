# How Travel Mood Map works

Python (FastAPI) serves the Angular site and the API from one address. PostgreSQL holds everything except photo files, and pgvector compares photos. The tables are in [`backend/schema.sql`](../backend/schema.sql), which runs safely on every start.

## Account types

| Account | How they join | What they get |
|---|---|---|
| Garden (wallet) | Sign a message with MetaMask or Jupiter on Solana | Tasks, bids, SOL payments, NFT icon |
| Craft shop | Email, password and full business contact details | Products, checkout, invoices, sold page |
| Influencer | Email and password | Social page previews, reels player on shared albums |
| Traveler | Email and password only | Purchases, money, car and green-living lists |
| Admin | One account, made on the server | Search, delete, settings, refund requests |

Everyone can share albums, 5 links an hour. Signed-in people are counted by account, and visitors by album and network.

Each link is its own album with its own copies of the chosen photos, so making a new one never changes an earlier one, and anyone with a link can open it on any computer. Deleting a photo removes it from every album it was in.

An account holder's link stays in their list until they delete it or it expires, even if every photo in it is deleted. Without an account, a link with no photos left is switched off.

The site starts light. It starts dark for signed-in influencers and on albums an influencer shared. The light and dark button overrides that until the page is reloaded.

## Garden tasks and SOL

1. The poster describes a task. The address or gate code goes in a private note that only the chosen helper sees.
2. Helpers bid from 0.0025 to 1 SOL in steps of 0.0025.
3. The poster accepts a bid, the helper marks it done, and **the poster pays the helper**.
4. The server builds the transfer with the exact amount, both wallets, a one-off reference address and a memo. The wallet shows it and signs it. The server never sees a private key.
5. The server reads the finalized transaction back from Solana. It counts as paid only when payer, payee, amount and reference all match.

`sol_payments` stores the network, both wallets, amount, reference, signature, slot, fee, status and any error. `payment_log` stores each step. Rejected, unfunded, expired and mismatched payments each get their own message, and only one live payment can exist for a task.

A browser wallet reports its own brand, so the site can prove someone owns a wallet but not that the app is really Jupiter.

## Shop orders

| Step | Rule |
|---|---|
| Buy | The buyer pays on Stripe's or Square's page. Money goes to the shop's own account. |
| Paid | The server reads the payment back and checks the amount before marking it paid. |
| Ship | The shop has 7 days to add a carrier, tracking number and proof photo. Otherwise the order is refunded. |
| Delivered | Shippo confirms delivery. Without it, the buyer's own confirmation is used. |
| Problem | The buyer can ask for a refund until 5 days after delivery. The shop and the admin both see it. |

Refunds use the shop's own balance. If a refund fails it is retried and shown to the shop and admin. **Before inviting shops you don't know, move to [Stripe Connect](https://docs.stripe.com/connect/direct-charges)**, which gives the site a formal role in their payments.

## Influencer pages

Page previews come from Open Graph data and `yt-dlp`. YouTube and TikTok pages list their videos. Instagram lists them only through its official API, for professional accounts with a token that [lasts 60 days](https://feedframer.com/docs/instagram-api). For other sites, paste video links by hand. The player keeps at most 5 previews in the visitor's browser and loads the next one on each side in advance. Videos open on their own site.

Influencers can share photos that have a privacy warning. Those start unticked for every link. A shared album gives visitors no photo IDs or warnings, and an influencer's photos are never used to match places in anyone else's photos.

## Pet

Python turns the account's icon into a 3D model with `trimesh`. A CLIP comparison decides whether the picture shows something living. Living icons get arms and legs and walk. Round icons roll. pgvector averages the photos in your album, or the shared album you're viewing, to set its pace and mood. Clicking it stops it and opens your visited links, grouped by who shared them. It also gives each account type a first-time tour.

A shared album shows the pet of whoever shared it, signed in or not, as it looks today. Changing your icon updates it on links you've already sent. If the sharer hid their pet or has no account, visitors see their own pet, if they have one.

The browser tab shows the pet's default picture, including one the admin uploads.

## Photo web and links web

Signed-in people see their own photos as a spider web. pgvector finds each photo's three closest neighbours, then adds the strongest threads needed so no group hangs loose. Bolder threads mean closer photos. With two or more open links, a second web joins the shared albums by their average photo, and names the pair of photos that brings two albums closest. It shows the 13 newest links. The photo web also fills the space beside an opened photo, and signed-out visitors see a sign-in prompt there instead. Both webs are left out of shared albums, so visitors never see them.

## Security

- **Passwords** use Argon2id. No one can rehash a password without knowing it, so old hashes are upgraded at the next sign-in. A weekly job reports how many are left.
- **Email confirmation** is off until the admin turns it on in Settings, which needs a working mail service.
- **Sign-in** uses a random token in an HttpOnly cookie. Only its hash is stored, and it is checked on every request. A reset ends every session.
- **SQL injection** is prevented by sending values separately from the SQL.
- **HTTPS** is required on the public address, with HSTS, a content security policy and a check that requests come from the site.
- **Encryption** covers payment keys, tokens, delivery addresses and private task notes. It depends on `SECRET_KEY`.
- **Privacy**: travelers' emails are never shown to anyone except the admin. Shops see a buyer's delivery address only for their own orders.
- **Outside links** are fetched only from public addresses, so a link can't reach your home network.

## Scheduled jobs

They run inside the Python service: pending payment checks, late-shipping refunds, delivery tracking, the password report and clean-up. The admin page shows the last result of each.

## Deleting

Deleting a share link deletes the shared copies. Your original photos stay in your album. The admin can delete links, photos, accounts, tasks, products, pages and recommendations. An open order can't be deleted until it's refunded or its refund window closes.

## API

| Area | Address |
|---|---|
| Photos, shares, places | `/api/photos`, `/api/shares`, `/api/web`, `/api/shared/{slug}`, `/api/places/*` |
| Accounts | `/api/register`, `/api/login`, `/api/logout`, `/api/session`, `/api/wallet/*`, `/api/password/*`, `/api/email/*`, `/api/me/*` |
| Tasks and SOL | `/api/chores/*`, `/api/sol-payments/*` |
| Shops and buyers | `/api/shop/*`, `/api/shops/{slug}`, `/api/products/{id}/buy`, `/api/purchases/*`, `/api/webhooks/{provider}/{shop}` |
| Influencers | `/api/socials/*`, `/api/reels/*`, `/api/shared/{slug}/reel` |
| Lists | `/api/life/*`, `/api/eco` |
| Pet and history | `/api/pet/*`, `/api/history/*` |
| Admin | `/api/admin/*` |
