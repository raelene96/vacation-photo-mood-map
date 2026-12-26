import { NgTemplateOutlet } from '@angular/common';
import { afterNextRender, Component, ElementRef, inject, input, output, signal, viewChild } from '@angular/core';

import { Api } from './api';
import { Notes } from './notes';
import { Session, User } from './session';
import { readForm, values, Work } from './ui';
import { Wallet, Wallets } from './wallet';

type Step = 'in' | 'new' | 'forgot' | 'reset';
type NewRole = 'regular' | 'craft' | 'influencer' | 'nft';

@Component({
  selector: 'app-account-dialog',
  imports: [NgTemplateOutlet, Notes],
  templateUrl: './account-dialog.html',
  styles: `
    fieldset {
      border: 0;
    }
    .part {
      gap: var(--space-3);
      justify-items: start;
      border-top: 1px solid var(--color-divider);
      padding-top: var(--space-4);
    }
    .wallet {
      gap: var(--space-2);
    }
  `,
})
export class AccountDialog {
  /** Set when the visitor opened a password reset link. */
  readonly resetToken = input('');
  readonly closed = output<void>();
  readonly entered = output<User>();

  private readonly api = inject(Api);
  protected readonly wallets = inject(Wallets);
  protected readonly session = inject(Session);
  protected readonly work = new Work();
  protected readonly step = signal<Step>('in');
  protected readonly role = signal<NewRole>('regular');
  protected readonly terms = signal(false);
  protected readonly roles: { id: NewRole; name: string; note: string }[] = [
    { id: 'regular', name: 'Traveler', note: 'Share albums, buy from shops, and keep money, car and green-living lists.' },
    { id: 'craft', name: 'Craft shop', note: 'Sell your products from a page you can share.' },
    { id: 'influencer', name: 'Influencer', note: 'Show your social pages and reels on shared albums.' },
    { id: 'nft', name: 'NFT or wallet owner', note: 'Share garden tasks, take bids and pay in SOL.' },
  ];

  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('dialog');

  constructor() {
    afterNextRender(() => {
      if (this.resetToken()) {
        this.step.set('reset');
      }
      this.dialog().nativeElement.showModal();
    });
  }

  protected close(): void {
    this.dialog().nativeElement.close();
  }

  protected go(step: Step): void {
    this.work.error.set('');
    this.work.done.set('');
    this.step.set(step);
  }

  protected signIn(event: Event): void {
    const { email, password } = Object.fromEntries(readForm(event)) as Record<string, string>;
    void this.work.run(async () => this.finish(await this.send('/api/login', { email, password })));
  }

  protected register(event: Event): void {
    const form = readForm(event);
    const { email, business_name, address, social_url, owner_name, phone } = values(form);
    const shop = { business_name, address, social_url, owner_name, phone, email };
    void this.work.run(async () =>
      this.finish(
        await this.send('/api/register', {
          role: this.role(),
          email,
          password: String(form.get('password')),
          accept_terms: true,
          ...(this.role() === 'craft' ? { shop } : {}),
        }),
      ),
    );
  }

  /** The wallet signs a one-time message, which proves ownership without moving any money. */
  protected useWallet(wallet: Wallet): void {
    void this.work.run(async () => {
      const account = await this.wallets.connect(wallet);
      const start = await this.api.request<{ nonce: string; message: string }>('POST', '/api/wallet/start', {
        wallet: account.address,
      });
      const signature = await this.wallets.sign(wallet, account, start.message);
      const user = await this.send('/api/wallet/finish', {
        nonce: start.nonce,
        signature,
        wallet_name: wallet.name,
        accept_terms: this.step() === 'new' && this.terms(),
      });
      await this.finish(user);
    });
  }

  protected forgot(event: Event): void {
    void this.work.run(
      () => this.api.request('POST', '/api/password/forgot', values(readForm(event))),
      'If that email has an account, a reset link is on its way.',
    );
  }

  protected async reset(event: Event): Promise<void> {
    const password = String(readForm(event).get('password'));
    const saved = await this.work.run(
      () => this.api.request('POST', '/api/password/reset', { token: this.resetToken(), password }),
      'Your new password is saved. Sign in with it.',
    );
    if (saved) {
      this.step.set('in');
    }
  }

  private async send(path: string, body: object): Promise<User> {
    const result = await this.api.request<User | { user: User }>('POST', path, body);
    return 'user' in result ? result.user : result;
  }

  private async finish(user: User): Promise<void> {
    await this.session.entered(user);
    this.entered.emit(user);
    this.close();
  }
}
