import { Component, computed, ElementRef, inject, input, OnDestroy, OnInit, output, signal } from '@angular/core';

import { layOut, strengths, Thread } from './web-layout';

export interface WebItem {
  id: string;
  src: string;
  label: string;
}

/** Draws pictures as a spider web. The caller decides what choosing one does. */
@Component({
  selector: 'app-web-view',
  template: `
    <div class="scroller">
      <div class="web" [style.width.px]="size().width" [style.height.px]="size().height" (pointerleave)="lit.set('')">
        <svg [attr.viewBox]="'0 0 ' + size().width + ' ' + size().height" [attr.width]="size().width" [attr.height]="size().height" aria-hidden="true">
          @for (d of silk(); track $index) {
            <path class="silk" [attr.d]="d" />
          }
          @for (line of lines(); track line.key) {
            <path class="thread" [class.thread--lit]="shown() === line.a || shown() === line.b" [class.thread--dim]="lit() && lit() !== line.a && lit() !== line.b" [attr.d]="line.d" [attr.stroke-width]="1 + line.strength * 2.5" [style.--strength]="0.35 + line.strength * 0.5" />
          }
        </svg>
        @for (spot of placed(); track spot.item.id) {
          <button
            type="button"
            [class.dim]="lit() && !joined().has(spot.item.id)"
            [class.chosen]="chosen() === spot.item.id"
            [style.left.px]="spot.x"
            [style.top.px]="spot.y"
            [style.width.px]="thumb()"
            [attr.aria-label]="spot.item.label"
            [attr.aria-pressed]="chosen() === null ? null : chosen() === spot.item.id"
            [title]="spot.item.label"
            (pointerenter)="point(spot.item.id)"
            (focus)="point(spot.item.id)"
            (blur)="lit.set('')"
            (click)="picked.emit(spot.item.id)"
            [attr.data-testid]="kind() + '-' + spot.item.id"
          >
            <img [src]="spot.item.src" alt="" loading="lazy" decoding="async" draggable="false" />
          </button>
        }
      </div>
    </div>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .scroller {
      max-height: 100%;
      overflow: auto;
      border: 1px solid var(--color-border);
      border-radius: var(--radius-xl);
      background: radial-gradient(closest-side, var(--color-surface-2), var(--color-surface));
    }
    .web {
      position: relative;
      margin-inline: auto;
    }
    svg {
      position: absolute;
      inset: 0;
      max-width: none;
    }
    path {
      fill: none;
    }
    .silk {
      stroke: var(--color-border);
      stroke-width: 1;
      opacity: 0.55;
    }
    .thread {
      stroke: var(--color-primary);
      stroke-linecap: round;
      opacity: var(--strength);
      transition: opacity var(--transition-interactive);
    }
    .thread--lit {
      opacity: 1;
    }
    .thread--dim {
      opacity: 0.1;
    }
    button {
      position: absolute;
      aspect-ratio: 1;
      transform: translate(-50%, -50%);
      overflow: hidden;
      border: 2px solid var(--color-surface-2);
      border-radius: 50%;
      background: var(--color-surface-offset);
      box-shadow: var(--shadow-md);
    }
    button:hover,
    button:focus-visible,
    .chosen {
      z-index: 1;
      border-color: var(--color-primary);
      transform: translate(-50%, -50%) scale(1.12);
    }
    button:focus-visible {
      border-radius: 50%;
    }
    .dim img {
      opacity: 0.35;
    }
    img {
      width: 100%;
      height: 100%;
      object-fit: cover;
      transition: opacity var(--transition-interactive);
    }
  `,
})
export class WebView implements OnInit, OnDestroy {
  readonly items = input.required<WebItem[]>();
  readonly threads = input.required<Thread[]>();
  /** Starts each picture's test id, such as "web-photo". */
  readonly kind = input.required<string>();
  /** The picture that's selected, or null when choosing one opens it instead. */
  readonly chosen = input<string | null>(null);
  readonly tallest = input(640);
  /** Takes all the height it's given, instead of working one out from its width. */
  readonly fill = input(false);
  readonly picked = output<string>();
  readonly pointed = output<string>();

  protected readonly lit = signal('');
  /** Whose threads stand out: the picture being pointed at, or else the selected one. */
  protected readonly shown = computed(() => this.lit() || this.chosen());
  private readonly room = signal(0);
  private readonly roomTall = signal(0);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
  private readonly watcher = new ResizeObserver(([{ contentRect }]) => {
    this.room.set(Math.floor(contentRect.width) - 2);
    this.roomTall.set(Math.floor(contentRect.height) - 2);
  });

  private readonly known = computed(() => new Map(this.items().map((item) => [item.id, item])));
  private readonly kept = computed(() => this.threads().filter(({ a, b }) => this.known().has(a) && this.known().has(b)));
  private readonly layout = computed(() => layOut(this.items().map((item) => item.id), this.kept()));

  /** Fills the space it has, and scrolls once there are too many pictures to tap comfortably. */
  protected readonly size = computed(() => {
    const least = (this.layout().rings * 2 + 1) * 58;
    const width = Math.max(this.room(), least);
    const height = this.fill() ? this.roomTall() : Math.min(width, this.tallest(), 300 + this.layout().rings * 130);
    return { width, height: Math.max(height, least) };
  });
  protected readonly thumb = computed(() => {
    const { width, height } = this.size();
    return Math.min(104, Math.max(48, Math.min(width, height) / (this.layout().rings * 2 + 1.6)));
  });
  protected readonly placed = computed(() => {
    const { width, height } = this.size();
    const edge = this.thumb() / 2 + 14;
    return this.layout().spots.map(({ id, x, y }) => ({
      item: this.known().get(id)!,
      x: width / 2 + x * (width / 2 - edge),
      y: height / 2 + y * (height / 2 - edge),
    }));
  });
  protected readonly lines = computed(() => {
    const at = new Map(this.placed().map((spot) => [spot.item.id, spot]));
    const strong = strengths(this.kept());
    return this.kept().map(({ a, b }, i) => ({ key: a + b, a, b, strength: strong[i], d: this.sag(at.get(a)!, at.get(b)!, 0.12) }));
  });
  /** The pale web behind everything: spokes, with strands hanging between them. */
  protected readonly silk = computed(() => {
    const { width, height } = this.size();
    const rings = this.layout().rings + 1;
    const at = (spoke: number, ring: number) => {
      const angle = ((spoke + 0.5) / 12) * 2 * Math.PI;
      return { x: width / 2 + (Math.sin(angle) * ring * width) / 2 / rings, y: height / 2 - (Math.cos(angle) * ring * height) / 2 / rings };
    };
    const paths = Array.from({ length: 12 }, (_, i) => `M${width / 2} ${height / 2}L${at(i, rings * 1.5).x} ${at(i, rings * 1.5).y}`);
    for (let ring = 0.5; ring <= rings * 1.5; ring += 0.5) {
      for (let spoke = 0; spoke < 12; spoke++) {
        paths.push(this.sag(at(spoke, ring), at(spoke + 1, ring), 0.12));
      }
    }
    return paths;
  });
  protected readonly joined = computed(() => {
    const lit = this.lit();
    return new Set([lit, ...this.kept().flatMap(({ a, b }) => (a === lit ? [b] : b === lit ? [a] : []))]);
  });

  ngOnInit(): void {
    this.watcher.observe(this.host);
  }

  ngOnDestroy(): void {
    this.watcher.disconnect();
  }

  protected point(id: string): void {
    this.lit.set(id);
    this.pointed.emit(id);
  }

  /** A strand between two points that hangs a little towards the middle, like silk. */
  private sag(from: { x: number; y: number }, to: { x: number; y: number }, pull: number): string {
    const { width, height } = this.size();
    const x = (from.x + to.x) / 2;
    const y = (from.y + to.y) / 2;
    return `M${from.x} ${from.y}Q${x + (width / 2 - x) * pull * 2} ${y + (height / 2 - y) * pull * 2} ${to.x} ${to.y}`;
  }
}
