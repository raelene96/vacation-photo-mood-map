import { Component, inject, OnDestroy, OnInit, signal } from '@angular/core';

import { SocialPage } from '../album';
import { Api } from '../api';
import { Notes } from '../notes';
import { Reel } from '../reels';
import { readForm, values, Work } from '../ui';

interface MyPages {
  socials: SocialPage[];
  manual_reels: Reel[];
  instagram_token: boolean;
}

/** Where influencers add their pages and reels. Both appear on every album they share. */
@Component({
  selector: 'app-socials-page',
  imports: [Notes],
  template: `
    <section class="page" aria-labelledby="socials-title">
      <div>
        <p class="label">Influencer</p>
        <h1 id="socials-title">Social pages and reels</h1>
        <p class="muted">Your pages show at the top of every album you share. Your reels show at the bottom.</p>
      </div>
      <app-notes [work]="work" />

      <section class="box" data-tour="socials">
        <h2>Social pages</h2>
        <form class="fields" (submit)="add($event, '/api/socials', 'Page added. Its preview will be ready in a moment.')">
          <label class="field">Link to your page <input name="url" type="url" required placeholder="https://www.youtube.com/@you" data-testid="input-social" /></label>
          <button class="btn btn--primary" [disabled]="work.busy()" data-testid="button-add-social">Add page</button>
        </form>
        <ul class="rows">
          @for (page of pages()?.socials; track page.id) {
            <li class="split" data-testid="row-social">
              <span class="cluster">
                <img class="avatar" [src]="api.src(page.image ?? '/api/icon')" alt="" referrerpolicy="no-referrer" />
                <span>
                  <strong>{{ page.title || page.url }}</strong><br />
                  <span class="muted">{{ page.platform }}, {{ page.status === 'loading' ? 'loading preview…' : page.reels + ' reels found' }}{{ page.note ? '. ' + page.note : '' }}</span>
                </span>
              </span>
              <span class="cluster">
                <button type="button" class="link" [disabled]="work.busy()" (click)="change('POST', '/api/socials/' + page.id + '/refresh')" data-testid="button-refresh-social">Refresh</button>
                <button type="button" class="link" [disabled]="work.busy()" (click)="change('DELETE', '/api/socials/' + page.id)" data-testid="button-remove-social">Remove</button>
              </span>
            </li>
          } @empty {
            <li class="muted">Add your first page above.</li>
          }
        </ul>
      </section>

      <section class="box" data-tour="reels">
        <h2>Single reels</h2>
        <p class="muted">YouTube and TikTok pages list their reels on their own. For Instagram, Facebook and other sites, paste links to the reels you want to show.</p>
        <form class="fields" (submit)="add($event, '/api/reels', 'Reel added.')">
          <label class="field">Link to a reel <input name="url" type="url" required data-testid="input-reel" /></label>
          <button class="btn btn--primary" [disabled]="work.busy()" data-testid="button-add-reel">Add reel</button>
        </form>
        <ul class="rows">
          @for (reel of pages()?.manual_reels; track reel.id) {
            <li class="split" data-testid="row-reel">
              <a [href]="reel.url" target="_blank" rel="noopener noreferrer">{{ reel.title || reel.url }}</a>
              <button type="button" class="link" [disabled]="work.busy()" (click)="change('DELETE', '/api/reels/' + reel.id)" data-testid="button-remove-reel">Remove</button>
            </li>
          }
        </ul>
      </section>

      <details class="fold">
        <summary data-testid="button-instagram">Instagram connection: {{ pages()?.instagram_token ? 'on' : 'off' }}</summary>
        <div>
          <p class="muted">With an Instagram business or creator account, an access token from <a href="https://developers.facebook.com/docs/instagram-platform" target="_blank" rel="noopener noreferrer">Meta for Developers</a> lists your reels automatically. It’s stored encrypted and renewed for you.</p>
          @if (pages()?.instagram_token) {
            <button type="button" class="btn" [disabled]="work.busy()" (click)="change('DELETE', '/api/socials/instagram-token')">Disconnect Instagram</button>
          } @else {
            <form class="fields" (submit)="saveToken($event)">
              <label class="field">Access token <input name="token" type="password" required minlength="20" autocomplete="off" data-testid="input-instagram-token" /></label>
              <button class="btn btn--primary" [disabled]="work.busy()">Connect</button>
            </form>
          }
        </div>
      </details>
    </section>
  `,
})
export class SocialsPage implements OnInit, OnDestroy {
  protected readonly api = inject(Api);
  protected readonly work = new Work();
  protected readonly pages = signal<MyPages | null>(null);
  private timer = 0;

  ngOnInit(): void {
    this.change('GET', '/api/socials');
  }

  ngOnDestroy(): void {
    clearTimeout(this.timer);
  }

  protected async add(event: Event, path: string, message: string): Promise<void> {
    const form = event.target as HTMLFormElement;
    const body = values(readForm(event));
    if (await this.work.run(() => this.send('POST', path, body), message)) {
      form.reset();
    }
  }

  protected saveToken(event: Event): void {
    const body = values(readForm(event));
    void this.work.run(() => this.send('PUT', '/api/socials/instagram-token', body), 'Instagram is connected.');
  }

  protected change(method: string, path: string): void {
    void this.work.run(() => this.send(method, path));
  }

  private async send(method: string, path: string, body?: object): Promise<void> {
    await this.api.request(method, path, body);
    await this.reload();
  }

  /** Previews load in the background, so look again until they're ready. */
  private async reload(): Promise<void> {
    clearTimeout(this.timer);
    this.pages.set(await this.api.request<MyPages>('GET', '/api/socials'));
    if (this.pages()?.socials.some((page) => page.status === 'loading')) {
      this.timer = window.setTimeout(() => void this.reload().catch(() => null), 4000);
    }
  }
}
