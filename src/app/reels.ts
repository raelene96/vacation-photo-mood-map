import { Component, effect, inject, input, signal, untracked } from '@angular/core';

import { Api } from './api';

export interface Reel {
  id: string;
  platform: string;
  url: string;
  title: string;
  image: string | null;
}

interface Node {
  reel: Reel;
  left: Node | null;
  right: Node | null;
}

const MAX_NODES = 5;

/**
 * Random reels from an influencer's pages. The ones already shown form a doubly linked list,
 * kept in this browser and capped at five. An arrow only fetches when that side has nothing yet.
 */
@Component({
  selector: 'app-reels',
  template: `
    @if (current(); as node) {
      <section class="reels" aria-labelledby="reels-title" data-testid="section-reels">
        <div>
          <p class="label">Reels</p>
          <h2 id="reels-title">More from this traveler</h2>
          <p class="muted">Each arrow picks a random reel. Videos open on their own site.</p>
        </div>
        <div class="player">
          <button type="button" class="btn" [disabled]="moving()" (click)="move('left')" aria-label="Previous reel" data-testid="button-reel-left">←</button>
          <a [href]="node.reel.url" target="_blank" rel="noopener noreferrer" data-testid="link-reel" aria-live="polite">
            @if (node.reel.image) {
              <img [src]="api.src(node.reel.image)" alt="" referrerpolicy="no-referrer" />
            }
            <span><small>{{ node.reel.platform }}</small>{{ node.reel.title || 'Watch this reel' }}</span>
          </a>
          <button type="button" class="btn" [disabled]="moving()" (click)="move('right')" aria-label="Next reel" data-testid="button-reel-right">→</button>
        </div>
      </section>
    }
  `,
  styles: `
    .reels {
      display: grid;
      gap: var(--space-6);
      margin-top: clamp(var(--space-10), 7vw, var(--space-20));
    }
    h2 {
      font-family: var(--font-display);
      font-size: var(--text-lg);
      letter-spacing: -0.035em;
    }
    .player {
      display: flex;
      align-items: center;
      justify-content: center;
      gap: var(--space-4);
    }
    a {
      position: relative;
      display: grid;
      align-items: end;
      width: min(18rem, 60vw);
      aspect-ratio: 9 / 16;
      overflow: hidden;
      border: 1px solid var(--color-border);
      border-radius: var(--radius-xl);
      background: var(--color-surface-offset);
      color: var(--color-text);
    }
    img {
      position: absolute;
      inset: 0;
      width: 100%;
      height: 100%;
      object-fit: cover;
    }
    span {
      position: relative;
      background: color-mix(in oklab, var(--color-surface) 92%, transparent);
      padding: var(--space-4);
      font-size: var(--text-sm);
      font-weight: 600;
    }
    small {
      display: block;
      color: var(--color-text-muted);
      font-weight: 400;
    }
  `,
})
export class Reels {
  readonly slug = input.required<string>();

  protected readonly api = inject(Api);
  protected readonly current = signal<Node | null>(null);
  protected readonly moving = signal(false);
  /** Fetched ahead of time, but not in the list until someone presses that arrow. */
  private readonly ready: Record<'left' | 'right', Promise<Reel> | null> = { left: null, right: null };

  constructor() {
    effect(() => {
      const slug = this.slug();
      untracked(() => void this.start(slug));
    });
  }

  protected async move(side: 'left' | 'right'): Promise<void> {
    const from = this.current();
    if (!from || this.moving()) {
      return;
    }
    let next = from[side];
    if (!next) {
      this.moving.set(true);
      try {
        next = this.attach(from, side, await (this.ready[side] ?? this.fetch()));
      } catch {
        return;
      } finally {
        this.ready[side] = null;
        this.moving.set(false);
      }
    }
    this.current.set(next);
    this.save();
    this.prepare();
  }

  private async start(slug: string): Promise<void> {
    this.current.set(this.restore(slug));
    try {
      if (!this.current()) {
        this.current.set({ reel: await this.fetch(), left: null, right: null });
        this.save();
      }
      this.prepare();
    } catch {
      // No reels yet, so the section stays hidden.
    }
  }

  private attach(from: Node, side: 'left' | 'right', reel: Reel): Node {
    const other = side === 'left' ? 'right' : 'left';
    const node: Node = { reel, left: null, right: null };
    node[other] = from;
    from[side] = node;
    if (this.list(node).length > MAX_NODES) {
      let end = node;
      while (end[other]) {
        end = end[other];
      }
      end[side]![other] = null;
    }
    return node;
  }

  private prepare(): void {
    for (const side of ['left', 'right'] as const) {
      if (!this.current()?.[side] && !this.ready[side]) {
        const reel = this.fetch();
        reel.then((r) => r.image && (new Image().src = this.api.src(r.image))).catch(() => (this.ready[side] = null));
        this.ready[side] = reel;
      }
    }
  }

  private fetch(): Promise<Reel> {
    return this.api.request('POST', `/api/shared/${encodeURIComponent(this.slug())}/reel`, {
      exclude: this.list(this.current()).map((node) => node.reel.id),
    });
  }

  private list(node: Node | null): Node[] {
    let first = node;
    while (first?.left) {
      first = first.left;
    }
    const nodes: Node[] = [];
    for (let at = first; at; at = at.right) {
      nodes.push(at);
    }
    return nodes;
  }

  private save(): void {
    const nodes = this.list(this.current());
    try {
      localStorage.setItem(
        `moodmap-reels-${this.slug()}`,
        JSON.stringify({ at: nodes.indexOf(this.current()!), reels: nodes.map((node) => node.reel) }),
      );
    } catch {
      // Storage is blocked, so the list lasts until the page closes.
    }
  }

  private restore(slug: string): Node | null {
    try {
      const { at, reels } = JSON.parse(localStorage.getItem(`moodmap-reels-${slug}`) ?? '{}') as { at: number; reels: Reel[] };
      const nodes = reels.slice(0, MAX_NODES).map((reel): Node => ({ reel, left: null, right: null }));
      nodes.forEach((node, index) => {
        node.left = nodes[index - 1] ?? null;
        node.right = nodes[index + 1] ?? null;
      });
      return nodes[at] ?? null;
    } catch {
      return null;
    }
  }
}
