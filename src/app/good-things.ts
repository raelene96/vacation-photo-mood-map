import { Component, HostListener, signal } from '@angular/core';

/** Friendly extras above the footer. New ones can be added to the row as more buttons. */
@Component({
  selector: 'app-good-things',
  template: `
    <section aria-labelledby="good-things-title" data-testid="section-good-things">
      <h2 id="good-things-title">Good things for you</h2>
      <span class="holder" (pointerenter)="open.set(true)" (pointerleave)="open.set(false)">
        <button class="btn" type="button" aria-describedby="vanish-note" (click)="open.set(true)" (focus)="open.set(true)" (blur)="open.set(false)" data-testid="button-vanish">Vanish from the web</button>
        <span id="vanish-note" role="tooltip" class="box" [hidden]="!open()" data-testid="text-vanish">Coming soon: Remove your images and personal information from the net.</span>
      </span>
    </section>
  `,
  styles: `
    section {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: center;
      gap: var(--space-3) var(--space-5);
      border-top: 1px solid var(--color-border);
      padding: var(--space-6) var(--space-4);
    }
    h2 {
      font-family: var(--font-display);
      font-size: var(--text-base);
      letter-spacing: -0.02em;
    }
    .holder {
      position: relative;
    }
    .box {
      position: absolute;
      bottom: 100%;
      left: 50%;
      z-index: 45;
      width: min(20rem, calc(100vw - 2rem));
      transform: translateX(-50%);
      box-shadow: var(--shadow-lg);
      font-size: var(--text-sm);
      text-align: center;
    }
    @media (max-width: 560px) {
      .box {
        top: 100%;
        bottom: auto;
      }
    }
    .box[hidden] {
      display: none;
    }
  `,
})
export class GoodThings {
  protected readonly open = signal(false);

  @HostListener('document:keydown.escape')
  protected close(): void {
    this.open.set(false);
  }
}
