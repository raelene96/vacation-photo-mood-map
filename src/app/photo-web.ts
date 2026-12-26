import { Component, computed, effect, inject, Injectable, input, output, signal, untracked } from '@angular/core';

import { Album } from './album';
import { Api } from './api';
import { Mood, PhotoItem } from './models';
import { Session } from './session';
import { date } from './ui';
import { Thread } from './web-layout';
import { WebItem, WebView } from './web-view';

interface AlbumThread extends Thread {
  photo_a: string;
  photo_b: string;
  in_both: number;
}

interface SharedAlbumSpot {
  slug: string;
  mood: Mood | 'all';
  created_at: string;
  photos: number;
  cover: string;
}

interface Web {
  threads: Thread[];
  albums: SharedAlbumSpot[];
  album_threads: AlbumThread[];
}

/** The signed-in person's own web. The page and the photo preview draw the same one. */
@Injectable({ providedIn: 'root' })
export class PhotoWebs {
  private readonly api = inject(Api);
  private readonly album = inject(Album);
  private readonly session = inject(Session);

  readonly web = signal<Web | null>(null);

  readonly byId = computed(() => new Map(this.album.photos().map((photo) => [String(photo.id), photo])));
  /** Only photos the web already knows, so new ones appear together with their threads. */
  readonly photos = computed<WebItem[]>(() => {
    const joined = new Set(this.web()?.threads.flatMap(({ a, b }) => [a, b]));
    return [...this.byId()].filter(([id]) => joined.has(id)).map(([id, photo]) => ({ id, src: photo.src, label: photo.title }));
  });
  /** Changes only when a photo or link is added or removed. */
  private readonly contents = computed(() => (this.session.user() ? [...this.byId().keys(), ...this.album.shares().map((share) => share.slug)].join() : ''));

  constructor() {
    // Several uploads in a row are drawn once, shortly after the last one.
    effect((onCleanup) => {
      const contents = this.contents();
      let current = true;
      const timer = setTimeout(async () => {
        const web = contents ? await this.api.request<Web>('GET', '/api/web').catch(() => null) : null;
        if (current) {
          this.web.set(web);
        }
      }, untracked(this.web) ? 500 : 0);
      onCleanup(() => {
        current = false;
        clearTimeout(timer);
      });
    });
  }
}

/** A signed-in person's photos, then their shared albums, joined by how alike they feel. */
@Component({
  selector: 'app-photo-web',
  imports: [WebView],
  template: `
    @if (photos().length > 1 && web()) {
      <section aria-labelledby="web-title" data-testid="section-photo-web">
        <div class="head">
          <div>
            <p class="label">Photo web</p>
            <h2 id="web-title">How your memories connect</h2>
          </div>
          <p class="muted">A bolder thread means two photos feel more alike. Pick one to open it.</p>
        </div>
        <app-web-view kind="web-photo" [items]="photos()" [threads]="web()!.threads" (picked)="open($event)" />
      </section>
    }

    @if (albums().length > 1) {
      <section aria-labelledby="links-web-title" data-testid="section-links-web">
        <div class="head">
          <div>
            <p class="label">Links web</p>
            <h2 id="links-web-title">How your shared albums connect</h2>
          </div>
          <p class="muted">Point at an album, or tap it, to see what ties it to the others.</p>
        </div>
        <div class="pair">
          <app-web-view kind="web-album" [items]="albums()" [threads]="web()!.album_threads" [chosen]="current().slug" [tallest]="380" (picked)="chosen.set($event)" (pointed)="chosen.set($event)" />
          @if (current(); as album) {
            <div class="box" aria-live="polite" data-testid="card-album-link">
              <h3>{{ name(album) }}</h3>
              <p class="muted">{{ album.photos }} photo{{ album.photos === 1 ? '' : 's' }}, shared {{ date(album.created_at) }}</p>
              @if (closest(); as link) {
                <div class="tie">
                  <img [src]="link.mine.src" [alt]="link.mine.title" />
                  <span aria-hidden="true"></span>
                  <img [src]="link.theirs.src" [alt]="link.theirs.title" />
                </div>
                <p>Most like your {{ name(link.album) }} from {{ date(link.album.created_at) }}. {{ link.both ? (link.both === 1 ? 'One photo is' : link.both + ' photos are') + ' in both.' : 'These two photos bring them closest.' }}</p>
              }
              <a class="btn" [href]="'#share=' + album.slug" data-testid="link-open-album">Open this album</a>
            </div>
          }
        </div>
      </section>
    }
  `,
  styles: `
    :host {
      display: block;
    }
    section {
      margin-top: clamp(var(--space-10), 7vw, var(--space-20));
    }
    .head {
      display: flex;
      flex-wrap: wrap;
      align-items: end;
      justify-content: space-between;
      gap: var(--space-2) var(--space-6);
      margin-bottom: var(--space-5);
    }
    h2,
    h3 {
      font-family: var(--font-display);
      letter-spacing: -0.02em;
    }
    h2 {
      font-size: var(--text-lg);
    }
    h3 {
      font-size: var(--text-base);
    }
    .pair {
      display: grid;
      grid-template-columns: minmax(0, 1fr) 20rem;
      gap: var(--space-5);
      align-items: start;
    }
    .tie {
      display: flex;
      align-items: center;
    }
    .tie img {
      width: 5.5rem;
      aspect-ratio: 1;
      border-radius: var(--radius-lg);
      object-fit: cover;
    }
    .tie span {
      flex: 1;
      height: 2px;
      background: var(--color-primary);
    }
    @media (max-width: 860px) {
      .pair {
        grid-template-columns: minmax(0, 1fr);
      }
    }
  `,
})
export class PhotoWeb {
  private readonly webs = inject(PhotoWebs);
  readonly opened = output<PhotoItem>();

  protected readonly date = date;
  protected readonly web = this.webs.web;
  protected readonly photos = this.webs.photos;
  private readonly byId = this.webs.byId;
  protected readonly chosen = signal('');

  private readonly shared = computed(() => (this.web()?.albums ?? []).filter((album) => this.byId().has(album.cover)));
  protected readonly albums = computed<WebItem[]>(() =>
    this.shared().map((album) => ({ id: album.slug, src: this.byId().get(album.cover)!.src, label: `${this.name(album)}, shared ${date(album.created_at)}` })),
  );
  protected readonly current = computed(() => this.shared().find((album) => album.slug === this.chosen()) ?? this.shared()[0]);
  /** The album most like the chosen one, and the photo from each that ties them together. */
  protected readonly closest = computed(() => {
    const slug = this.current()?.slug;
    const link = this.web()?.album_threads.find(({ a, b }) => a === slug || b === slug); // strongest first
    if (!link) {
      return null;
    }
    const first = link.a === slug;
    const album = this.shared().find((other) => other.slug === (first ? link.b : link.a));
    const mine = this.byId().get(first ? link.photo_a : link.photo_b);
    const theirs = this.byId().get(first ? link.photo_b : link.photo_a);
    return album && mine && theirs ? { album, mine, theirs, both: link.in_both } : null;
  });

  protected name(album: SharedAlbumSpot): string {
    return album.mood === 'all' ? 'full album' : `${album.mood} album`;
  }

  protected open(id: string): void {
    this.opened.emit(this.byId().get(id)!);
  }
}

/** The same photo web beside an opened photo. Picking another photo opens that one instead. */
@Component({
  selector: 'app-preview-web',
  imports: [WebView],
  template: `
    @if (webs.photos().length > 1) {
      <h2>How your memories connect</h2>
      <app-web-view kind="preview-web" [items]="webs.photos()" [threads]="webs.web()!.threads" [chosen]="current()" [fill]="true" (picked)="opened.emit(webs.byId().get($event)!)" />
    } @else if (webs.byId().size < 2) {
      <p class="muted" data-testid="text-web-empty">Add two or more photos and they’ll connect here in a web.</p>
    }
  `,
  styles: `
    :host {
      display: flex;
      flex-direction: column;
      gap: var(--space-4);
      height: 100%;
    }
    h2 {
      font-family: var(--font-display);
      font-size: var(--text-lg);
      letter-spacing: -0.02em;
    }
    app-web-view {
      flex: 1;
      min-height: 0;
    }
    p {
      margin: auto;
    }
  `,
})
export class PreviewWeb {
  protected readonly webs = inject(PhotoWebs);
  /** The photo that's open now. */
  readonly current = input.required<string>();
  readonly opened = output<PhotoItem>();
}
