import { Component, computed, effect, ElementRef, HostListener, inject, input, OnDestroy, output, signal, untracked, viewChild } from '@angular/core';

import { AlbumOwner } from './album';
import { Api } from './api';
import { Mood } from './models';
import { Notes } from './notes';
import type { PetScene } from './pet-scene';
import { TOURS } from './pet-tour';
import { Session } from './session';
import { date, Work } from './ui';

interface Visit {
  slug: string;
  category: 'nft' | 'craft' | 'influencer' | 'regular';
  kind: 'album' | 'shop';
  title: string;
  visited_at: string;
  open: boolean;
}

const CATEGORIES = [
  { title: 'NFT and Jupiter owners', category: 'nft' },
  { title: 'Craft shops', category: 'craft' },
  { title: 'Influencers', category: 'influencer' },
  { title: 'Travelers', category: 'regular' },
];

/** The pet: a 3D version of someone's icon that wanders, gives a tour, and keeps their link history. */
@Component({
  selector: 'app-pet',
  imports: [Notes],
  template: `
    <button #walker type="button" class="walker" (click)="toggle()" [attr.aria-expanded]="open()" aria-controls="pet-panel" [attr.aria-label]="(owner() ? 'Pet of the person who shared this album' : 'Your pet') + '. Open its menu'" data-testid="button-pet">
      <canvas #canvas [hidden]="flat()" width="132" height="132"></canvas>
      @if (flat()) {
        <img class="avatar avatar--large" [src]="icon()" alt="" />
      }
    </button>

    @if (open()) {
      <section id="pet-panel" class="box panel" [attr.aria-label]="owner() ? 'Pet menu' : 'Your pet'" data-testid="panel-pet">
        @if (step(); as now) {
          <p aria-live="polite" data-testid="text-tour">{{ now.text }}</p>
          <div class="split">
            <button type="button" class="btn btn--primary" (click)="next()" data-testid="button-tour-next">{{ at() === steps().length - 1 ? 'Done' : 'Next' }}</button>
            <span class="muted">{{ at() + 1 }} of {{ steps().length }}</span>
            <button type="button" class="link" (click)="endTour()" data-testid="button-tour-skip">Skip tour</button>
          </div>
        } @else {
          <div class="split">
            <h2>{{ session.user() ? 'Links you’ve opened' : 'Hello' }}</h2>
            <button type="button" class="btn" (click)="toggle()" data-testid="button-close-pet">Close</button>
          </div>
          @if (owner()) {
            <p class="muted" data-testid="text-pet-owner">This pet belongs to the person who shared this album.</p>
          }
          @if (!session.user()) {
            <div><button type="button" class="btn btn--primary" (click)="signIn.emit()" data-testid="button-pet-sign-in">Sign in for a pet of your own</button></div>
          }
          <app-notes [work]="work" />
          @for (group of groups(); track group.title) {
            <details class="fold">
              <summary data-testid="button-history">{{ group.title }} ({{ group.visits.length }})</summary>
              <div>
                <ul class="rows">
                  @for (visit of group.visits; track visit.kind + visit.slug) {
                    <li data-testid="row-history">
                      @if (visit.open) {
                        <a [href]="(visit.kind === 'shop' ? '#shop=' : '#share=') + visit.slug">{{ visit.title }}</a>
                      } @else {
                        <span>{{ visit.title }} <span class="muted">(closed)</span></span>
                      }
                      <p class="muted">{{ date(visit.visited_at) }}</p>
                      @if (confirming() === visit) {
                        <div class="cluster">
                          <button type="button" class="btn btn--primary" [disabled]="work.busy()" (click)="forget(visit)" data-testid="button-confirm-history">Delete from history</button>
                          <button type="button" class="link" (click)="confirming.set(null)">Keep</button>
                        </div>
                      } @else {
                        <button type="button" class="link" (click)="confirming.set(visit)" data-testid="button-delete-history">Delete</button>
                      }
                    </li>
                  } @empty {
                    <li class="muted">Nothing here yet.</li>
                  }
                </ul>
              </div>
            </details>
          }
          @if (!owner()) {
            <div class="cluster">
              <button type="button" class="link" (click)="startTour()" data-testid="button-start-tour">Take the tour</button>
              <button type="button" class="link" [disabled]="work.busy()" (click)="hide()" data-testid="button-hide-pet">Hide my pet</button>
            </div>
          }
        }
      </section>
    }
  `,
  styles: `
    .walker {
      position: fixed;
      bottom: 0;
      left: 0;
      z-index: 35;
      display: grid;
      place-items: center;
      width: 132px;
      height: 132px;
      background: none;
      transition: none;
    }
    canvas {
      width: 132px;
      height: 132px;
    }
    canvas[hidden] {
      display: none;
    }
    .panel {
      position: fixed;
      right: var(--space-4);
      bottom: 140px;
      z-index: 40;
      width: min(24rem, calc(100vw - 2rem));
      max-height: min(32rem, calc(100dvh - 170px));
      overflow: auto;
      box-shadow: var(--shadow-lg);
    }
    h2 {
      font-size: var(--text-base);
    }
  `,
})
export class Pet implements OnDestroy {
  /** The shared album on screen, whose mood the pet picks up. Empty means your own photos. */
  readonly share = input('');
  /** Whoever shared that album, when the pet is theirs. Null when it's your own. */
  readonly owner = input<AlbumOwner | null>(null);
  readonly signIn = output();

  private readonly api = inject(Api);
  protected readonly session = inject(Session);
  protected readonly date = date;
  protected readonly work = new Work();
  protected readonly open = signal(false);
  protected readonly flat = signal(false);
  protected readonly at = signal(-1);
  protected readonly confirming = signal<Visit | null>(null);
  private readonly visits = signal<Visit[]>([]);

  protected readonly steps = computed(() => {
    const role = this.session.user()?.role ?? 'admin';
    return role === 'admin' ? [] : TOURS[role];
  });
  protected readonly step = computed(() => this.steps()[this.at()]);
  protected readonly groups = computed(() =>
    (this.session.user() ? CATEGORIES : []).map((group) => ({ ...group, visits: this.visits().filter((visit) => visit.category === group.category) })),
  );

  private readonly canvas = viewChild.required<ElementRef<HTMLCanvasElement>>('canvas');
  private readonly walker = viewChild.required<ElementRef<HTMLButtonElement>>('walker');
  protected readonly icon = computed(() => {
    const owner = this.owner();
    return owner ? this.api.src(owner.icon ?? '/api/icon') : this.session.icon();
  });
  /** Where the 3D model comes from. The version changes whenever its owner changes their icon. */
  private readonly model = computed(() => {
    const theirs = this.owner()?.pet?.version;
    const mine = this.session.user()?.pet?.version;
    return theirs ? `/api/shared/${encodeURIComponent(this.share())}/pet?v=${theirs}` : mine ? `/api/pet/model?v=${mine}` : '';
  });
  private readonly toured = computed(() => !!this.owner() || (this.session.user()?.pet?.toured ?? true));
  private scene: PetScene | null = null;
  private mood: Mood = 'calm';
  private gone = false;

  constructor() {
    effect(() => {
      const model = this.model();
      if (model) {
        untracked(() => void this.draw(model));
      }
    });
    effect(() => {
      const share = this.share();
      untracked(() => void this.feel(share));
    });
    effect(() => {
      if (!this.toured()) {
        untracked(() => this.startTour());
      }
    });
  }

  ngOnDestroy(): void {
    this.gone = true;
    this.scene?.stop();
    this.point('');
  }

  @HostListener('document:keydown.escape')
  protected onEscape(): void {
    if (this.open() && !this.step()) {
      this.toggle();
    }
  }

  protected toggle(): void {
    if (this.step()) {
      return;
    }
    this.setOpen(!this.open());
    if (this.open() && this.session.user()) {
      void this.work.run(async () => this.visits.set(await this.api.request('GET', '/api/history')));
    }
  }

  protected forget(visit: Visit): void {
    void this.work.run(async () => {
      await this.api.request('DELETE', `/api/history/${visit.kind}/${visit.slug}`);
      this.visits.set(await this.api.request('GET', '/api/history'));
    }, 'Deleted from your history.');
  }

  protected hide(): void {
    void this.work.run(async () => {
      await this.api.request('PUT', '/api/pet', { hidden: true });
      await this.session.load();
    });
  }

  protected startTour(): void {
    this.setOpen(true);
    this.show(0);
  }

  protected next(): void {
    if (this.at() < this.steps().length - 1) {
      this.show(this.at() + 1);
    } else {
      this.endTour();
    }
  }

  protected endTour(): void {
    this.at.set(-1);
    this.point('');
    this.setOpen(false);
    void this.api
      .request('PUT', '/api/pet', { toured: true })
      .then(() => this.session.load())
      .catch(() => null);
  }

  private show(index: number): void {
    this.at.set(index);
    const step = this.steps()[index];
    if (location.hash.slice(1) !== step.page) {
      location.hash = step.page;
    }
    this.point(step.target);
  }

  /** Pages load on demand, so wait a moment for the part being pointed at. */
  private point(target: string, tries = 20): void {
    document.querySelectorAll('.tour-target').forEach((element) => element.classList.remove('tour-target'));
    if (!target || this.gone) {
      return;
    }
    const element = document.querySelector<HTMLElement>(`[data-tour="${target}"]`);
    if (element) {
      element.classList.add('tour-target');
      element.scrollIntoView({ block: 'center' });
    } else if (tries) {
      setTimeout(() => this.step()?.target === target && this.point(target, tries - 1), 150);
    }
  }

  private setOpen(open: boolean): void {
    this.open.set(open);
    if (this.scene) {
      this.scene.paused = open;
    }
  }

  private async feel(share: string): Promise<void> {
    try {
      const { mood } = await this.api.request<{ mood: Mood }>('GET', `/api/pet/motion?share=${encodeURIComponent(share)}`);
      this.mood = mood;
      if (this.scene) {
        this.scene.mood = mood;
      }
    } catch {
      // It keeps the mood it had.
    }
  }

  private async draw(address: string): Promise<void> {
    try {
      const [{ PetScene }, model] = await Promise.all([import('./pet-scene'), this.api.bytes(address)]);
      if (this.gone || address !== this.model()) {
        return;
      }
      const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
      const walker = this.walker().nativeElement;
      this.scene ??= new PetScene(this.canvas().nativeElement, (x) => (walker.style.transform = `translateX(${x}px)`), still);
      this.scene.mood = this.mood;
      this.scene.paused = this.open();
      await this.scene.load(model);
      this.flat.set(false);
    } catch {
      if (this.gone || address !== this.model()) {
        return;
      }
      // Without 3D graphics, the pet is a still picture of the icon.
      this.flat.set(true);
      this.walker().nativeElement.style.transform = `translateX(${innerWidth - 156}px)`;
    }
  }
}
