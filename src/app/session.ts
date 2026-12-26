import { computed, inject, Injectable, signal } from '@angular/core';

import { Album } from './album';
import { Api } from './api';

export type Role = 'nft' | 'craft' | 'influencer' | 'regular' | 'admin';

export interface User {
  id: string;
  role: Role;
  email: string | null;
  email_verified: boolean;
  wallet: string | null;
  wallet_name: string | null;
  icon: string | null;
  icon_source: string;
  shop_slug: string | null;
  pet: { body: 'round' | 'limbed'; version: string; hidden: boolean; toured: boolean } | null;
}

interface SessionInfo {
  user: User | null;
  network: 'devnet' | 'mainnet';
  email_ready: boolean;
  confirm_email: boolean;
}

/** Who is signed in. The server checks this again on every request. */
@Injectable({ providedIn: 'root' })
export class Session {
  private readonly api = inject(Api);
  private readonly album = inject(Album);

  readonly user = signal<User | null>(null);
  readonly network = signal<'devnet' | 'mainnet'>('devnet');
  readonly emailReady = signal(false);
  /** Off until the admin switches on email confirmation. */
  readonly confirmsEmail = signal(false);
  readonly ready = signal(false);
  readonly icon = computed(() => this.api.src(this.user()?.icon ?? '/api/icon'));

  async load(): Promise<void> {
    if (this.api.enabled) {
      try {
        const info = await this.api.request<SessionInfo>('GET', '/api/session');
        this.user.set(info.user);
        this.network.set(info.network);
        this.emailReady.set(info.email_ready);
        this.confirmsEmail.set(info.confirm_email);
      } catch {
        // The gallery explains when the API can't be reached.
      }
    }
    this.ready.set(true);
  }

  /** Photos added before signing in now belong to the account, so the old key is dropped. */
  async entered(user: User): Promise<void> {
    this.api.setAlbumKey('');
    this.user.set(user);
    await this.album.load();
  }

  async leave(): Promise<void> {
    await this.api.request('POST', '/api/logout');
    this.forget();
  }

  forget(): void {
    this.user.set(null);
    this.album.clear();
  }
}
