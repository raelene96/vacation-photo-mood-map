import { Component, ElementRef, HostListener, inject, signal, viewChild } from '@angular/core';

import { Album, formatDate } from './album';
import { ShareLink } from './models';
import { Notes } from './notes';
import { Work } from './ui';

const WHEN = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });

/** Every link this person has shared, in the header. Deleting one deletes the shared album with it. */
@Component({
  selector: 'app-links-menu',
  imports: [Notes],
  template: `
    <details #menu data-testid="menu-links">
      <summary class="btn" data-testid="button-links">Links ({{ album.shares().length }})</summary>
      <div class="box">
        <app-notes [work]="work" />
        <ul class="rows">
          @for (share of album.shares(); track share.slug) {
            <li data-testid="row-menu-link">
              <a [href]="'#share=' + share.slug" data-testid="link-shared-album">{{ share.photos }} photo{{ share.photos === 1 ? '' : 's' }}, shared {{ when(share.created_at) }}</a>
              <p class="muted">Open until {{ formatDate(share.expires_at) }}</p>
              @if (confirming() === share.slug) {
                <p class="muted">This deletes the shared album and its copies. Your own photos stay.</p>
                <div class="cluster">
                  <button type="button" class="btn btn--primary" [disabled]="work.busy()" (click)="remove(share)" data-testid="button-confirm-delete-link">Delete link and album</button>
                  <button type="button" class="link" (click)="confirming.set('')">Keep</button>
                </div>
              } @else {
                <div class="cluster">
                  <button type="button" class="link" (click)="copy(share)" data-testid="button-copy-menu-link">Copy</button>
                  <button type="button" class="link" (click)="confirming.set(share.slug)" data-testid="button-delete-link">Delete</button>
                </div>
              }
            </li>
          } @empty {
            <li class="muted">Links you share show up here.</li>
          }
        </ul>
      </div>
    </details>
  `,
  styles: `
    details {
      position: relative;
    }
    summary {
      white-space: nowrap;
      list-style: none;
      cursor: pointer;
    }
    .box {
      position: absolute;
      right: 0;
      z-index: 30;
      width: min(22rem, calc(100vw - 2rem));
      max-height: 60vh;
      margin-top: var(--space-2);
      overflow: auto;
      overscroll-behavior: contain;
      box-shadow: var(--shadow-lg);
    }
    @media (max-width: 560px) {
      summary {
        padding-inline: var(--space-3);
        font-size: 0.875rem;
      }
    }
    @media (max-width: 700px) {
      details {
        position: static;
      }
      .box {
        right: 1rem;
      }
    }
  `,
})
export class LinksMenu {
  protected readonly album = inject(Album);
  protected readonly formatDate = formatDate;
  protected readonly when = (iso: string): string => WHEN.format(new Date(iso));
  protected readonly work = new Work();
  protected readonly confirming = signal('');

  private readonly menu = viewChild.required<ElementRef<HTMLDetailsElement>>('menu');

  @HostListener('document:click', ['$event'])
  protected onClick(event: Event): void {
    if (!event.composedPath().includes(this.menu().nativeElement)) {
      this.close();
    }
  }

  /** Only the page scrolling counts. The list can still be scrolled while it's open. */
  @HostListener('window:scroll')
  protected onScroll(): void {
    this.close();
  }

  @HostListener('keydown.escape')
  protected onEscape(): void {
    if (this.menu().nativeElement.open) {
      this.close();
      this.menu().nativeElement.querySelector('summary')!.focus();
    }
  }

  private close(): void {
    this.menu().nativeElement.open = false;
    this.confirming.set('');
  }

  protected copy(share: ShareLink): void {
    const link = `${location.origin}${location.pathname}#share=${share.slug}`;
    void this.work.run(() => navigator.clipboard.writeText(link), 'Link copied.');
  }

  protected remove(share: ShareLink): void {
    void this.work.run(async () => {
      await this.album.stopSharing(share.slug);
      this.confirming.set('');
    }, 'Link and shared album deleted.');
  }
}
