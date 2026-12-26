import {
  afterNextRender,
  Component,
  computed,
  ElementRef,
  inject,
  input,
  output,
  signal,
  viewChild,
} from '@angular/core';

import { Album, formatDate } from './album';
import { describeReasons, Mood, PhotoItem, ShareLink } from './models';
import { Session } from './session';

const MAX_SHARED = 40;

@Component({
  selector: 'app-share-dialog',
  templateUrl: './share-dialog.html',
  styleUrl: './share-dialog.css',
})
export class ShareDialog {
  readonly mood = input.required<Mood | 'all'>();
  readonly closed = output<void>();

  protected readonly album = inject(Album);
  protected readonly describeReasons = describeReasons;
  protected readonly formatDate = formatDate;
  protected readonly maxShared = MAX_SHARED;
  protected readonly isLocal = ['localhost', '127.0.0.1'].includes(location.hostname);
  protected readonly expiryOptions = [
    { days: 1, label: '1 day' },
    { days: 7, label: '7 days' },
    { days: 30, label: '30 days' },
    { days: 365, label: '1 year' },
  ];

  protected readonly clear = computed(() => this.album.photos().filter((p) => !p.reasons?.length));
  protected readonly leftOut = computed(() => this.album.photos().filter((p) => p.reasons?.length));
  protected readonly unticked = signal<ReadonlySet<PhotoItem['id']>>(new Set());
  protected readonly ready = computed(() => this.clear().filter((p) => !this.unticked().has(p.id)));

  /** Influencers decide about photos with warnings themselves. Each one starts unticked for every link. */
  protected readonly mayInclude = inject(Session).user()?.role === 'influencer';
  protected readonly included = signal<ReadonlySet<PhotoItem['id']>>(new Set());
  protected readonly chosen = computed(() => [...this.ready(), ...this.leftOut().filter((p) => this.included().has(p.id))]);

  /** Opens on the current mood, unless none of the chosen photos have it. */
  protected readonly opensOn = computed<Mood | 'all'>(() => {
    const mood = this.mood();
    return mood !== 'all' && this.chosen().some((p) => p.moods.includes(mood)) ? mood : 'all';
  });

  protected readonly days = signal(30);
  protected readonly busy = signal(false);
  protected readonly status = signal('');
  protected readonly error = signal('');

  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('dialog');

  constructor() {
    afterNextRender(() => this.dialog().nativeElement.showModal());
  }

  protected close(): void {
    this.dialog().nativeElement.close();
  }

  protected toggle(photo: PhotoItem): void {
    this.status.set('');
    this.unticked.update((current) => flip(current, photo.id));
  }

  protected tickAll(ticked: boolean): void {
    this.status.set('');
    this.unticked.set(new Set(ticked ? [] : this.clear().map((photo) => photo.id)));
  }

  protected include(photo: PhotoItem): void {
    this.status.set('');
    this.included.update((current) => flip(current, photo.id));
  }

  protected linkFor(share: ShareLink): string {
    return `${location.origin}${location.pathname}#share=${share.slug}`;
  }

  protected async create(): Promise<void> {
    await this.run(async () => {
      const ids = this.chosen().map((photo) => photo.id);
      await this.album.share(ids, this.opensOn(), this.days());
      this.status.set('Your link is ready.');
    });
  }

  protected async stop(share: ShareLink): Promise<void> {
    await this.run(async () => {
      const removed = await this.album.stopSharing(share.slug);
      this.status.set(
        removed
          ? 'That link is off. Its copies on BasePic are deleted and can take a minute to disappear.'
          : 'That link is off. BasePic hasn’t confirmed deleting the copies yet, so this will be retried.',
      );
    });
  }

  protected async copy(share: ShareLink): Promise<void> {
    try {
      await navigator.clipboard.writeText(this.linkFor(share));
      this.status.set('Link copied.');
    } catch {
      this.status.set('Copying is blocked here. Select the link and copy it yourself.');
    }
  }

  private async run(action: () => Promise<void>): Promise<void> {
    this.busy.set(true);
    this.status.set('');
    this.error.set('');
    try {
      await action();
    } catch (error) {
      this.error.set((error as Error).message);
    } finally {
      this.busy.set(false);
    }
  }
}

function flip<T>(items: ReadonlySet<T>, item: T): ReadonlySet<T> {
  const next = new Set(items);
  if (!next.delete(item)) {
    next.add(item);
  }
  return next;
}
