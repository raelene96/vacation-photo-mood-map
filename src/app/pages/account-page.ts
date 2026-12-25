import { Component, computed, inject, OnDestroy, signal } from '@angular/core';

import { Api } from '../api';
import { Notes } from '../notes';
import { Session, User } from '../session';
import { readForm, values, Work } from '../ui';

interface Nft {
  id: string;
  name: string;
  image: string;
}

const KINDS = { nft: 'Wallet owner', craft: 'Craft shop', influencer: 'Influencer', regular: 'Traveler', admin: 'Admin' };

@Component({
  selector: 'app-account-page',
  imports: [Notes],
  templateUrl: './account-page.html',
  styles: `
    .nfts button {
      width: 100%;
      cursor: pointer;
    }
  `,
})
export class AccountPage implements OnDestroy {
  protected readonly api = inject(Api);
  protected readonly session = inject(Session);
  protected readonly work = new Work();
  protected readonly security = new Work();
  protected readonly kind = computed(() => KINDS[this.session.user()?.role ?? 'regular']);

  protected readonly nfts = signal<Nft[] | null>(null);
  /** The icon being considered. Nothing changes until it's saved. */
  protected readonly preview = signal<{ src: string; file?: File; nft?: Nft } | null>(null);
  protected readonly closing = signal(false);

  ngOnDestroy(): void {
    this.clearPreview();
  }

  protected choose(event: Event): void {
    const file = (event.target as HTMLInputElement).files?.[0];
    if (file) {
      this.clearPreview();
      this.preview.set({ src: URL.createObjectURL(file), file });
    }
  }

  protected chooseNft(nft: Nft): void {
    this.clearPreview();
    this.preview.set({ src: nft.image, nft });
  }

  protected clearPreview(): void {
    const current = this.preview();
    if (current?.file) {
      URL.revokeObjectURL(current.src);
    }
    this.preview.set(null);
  }

  protected loadNfts(): void {
    void this.work.run(async () => this.nfts.set(await this.api.request<Nft[]>('GET', '/api/me/nfts')));
  }

  protected saveIcon(): void {
    const choice = this.preview();
    void this.work.run(async () => {
      if (choice?.file) {
        const form = new FormData();
        form.append('image', choice.file);
        this.update(await this.api.request('POST', '/api/me/icon', form));
      } else if (choice?.nft) {
        this.update(await this.api.request('PUT', '/api/me/icon/nft', { asset_id: choice.nft.id }));
      }
      this.clearPreview();
    }, 'Icon saved. Your pet now looks like it.');
  }

  protected resetIcon(): void {
    void this.work.run(async () => this.update(await this.api.request('DELETE', '/api/me/icon')), 'Back to the default icon.');
  }

  protected setPet(hidden: boolean, toured?: boolean): void {
    void this.work.run(async () => {
      await this.api.request('PUT', '/api/pet', { hidden, ...(toured === undefined ? {} : { toured }) });
      await this.session.load();
    });
  }

  protected resend(): void {
    void this.security.run(() => this.api.request('POST', '/api/email/resend'), 'Check your inbox for the confirmation link.');
  }

  protected async changePassword(event: Event): Promise<void> {
    const form = event.target as HTMLFormElement;
    const body = Object.fromEntries(readForm(event));
    if (await this.security.run(() => this.api.request('PUT', '/api/me/password', body), 'Password changed. Other devices are signed out.')) {
      form.reset();
    }
  }

  protected leave(): void {
    void this.security.run(async () => {
      await this.session.leave();
      location.hash = '';
    });
  }

  protected closeAccount(event: Event): void {
    const { password = '' } = values(readForm(event));
    void this.security.run(async () => {
      await this.api.request('POST', '/api/me/close', { password });
      this.session.forget();
      location.hash = '';
    });
  }

  private update(result: User | { user: User }): void {
    this.session.user.set('user' in result ? result.user : result);
  }
}
