# The database

The site needs one PostgreSQL database with pgvector. Python connects to it with `DATABASE_URL` in `backend/.env`, and creates every table itself when it starts. Cloudflare connects visitors to Python and never to the database, so don't add a Cloudflare address for port 5432.

Album photo files are in `backend/data/photos`, not in the database. Icons, product pictures and shipping proofs are in the database.

## On your own Ubuntu

```bash
sudo apt update
sudo apt install -y postgresql postgresql-16-pgvector
sudo systemctl enable --now postgresql
sudo -u postgres psql
```

At the `postgres=#` prompt. Skip a line if it says the role or database already exists:

```sql
CREATE ROLE moodmap LOGIN PASSWORD 'moodmap';
CREATE DATABASE moodmap OWNER moodmap;
\c moodmap
CREATE EXTENSION IF NOT EXISTS vector;
\q
```

In `backend/.env`:

```
DATABASE_URL=postgresql://moodmap:moodmap@localhost:5432/moodmap
```

This password is only safe because PostgreSQL accepts connections from this computer alone. Keep it that way.

## Moving to PlanetScale

1. Create a **Postgres** database at PlanetScale, create a role, and copy its connection details. Use port **5432**, not 6432.
2. Its PostgreSQL is newer than Ubuntu's, and the backup tool must be at least as new. Replace `18` if your database shows another version:

   ```bash
   sudo apt install -y postgresql-common
   sudo /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh
   sudo apt install -y postgresql-client-18
   ```

3. Stop the site, copy the data, and add the tables. Keep the single quotes. If you sign in to `psql` as a role that can't create extensions, run the `CREATE EXTENSION` line with the default role.

   ```bash
   sudo systemctl stop moodmap
   cd ~/vacation-photo-mood-map/backend
   NEW='postgresql://USER:PASSWORD@HOST:5432/postgres?sslmode=verify-full&sslrootcert=system'
   pg_dump --no-owner --no-privileges -Fc -f /tmp/moodmap.dump postgresql://moodmap:moodmap@localhost:5432/moodmap
   psql "$NEW" -c 'CREATE EXTENSION IF NOT EXISTS vector;'
   pg_restore --no-owner --no-privileges --dbname "$NEW" /tmp/moodmap.dump
   ```

   Messages about the `vector` extension's owner or comment are harmless.

4. Put the new address in `backend/.env` in quotes, then start the site:

   ```
   DATABASE_URL='postgresql://USER:PASSWORD@HOST:5432/postgres?sslmode=verify-full&sslrootcert=system'
   ```

   ```bash
   sudo systemctl start moodmap
   ```

To go back, restore the old `DATABASE_URL` and restart. Changes made in between stay behind.
