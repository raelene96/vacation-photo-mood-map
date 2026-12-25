import { Component, computed, inject, OnInit, signal } from '@angular/core';

import { Api } from '../api';
import { Notes } from '../notes';
import { Session } from '../session';
import { date, readForm, sol, toLamports, values, Work } from '../ui';
import { WalletError, Wallets } from '../wallet';

interface Bid {
  id: string;
  lamports: number;
  message: string;
  bidder: string;
  icon: string | null;
  mine: boolean;
  accepted: boolean;
}

interface Payment {
  id: string;
  title?: string;
  sent?: boolean;
  status: 'pending' | 'submitted' | 'confirmed' | 'failed' | 'expired';
  network: string;
  lamports: number;
  explorer: string | null;
  error: string | null;
  created_at: string;
  confirmed_at: string | null;
}

interface Chore {
  id: string;
  kind: 'water' | 'fertilize' | 'trim' | 'spray';
  title: string;
  area: string;
  instructions: string;
  private_notes: string | null;
  status: 'open' | 'assigned' | 'done' | 'paid' | 'cancelled';
  created_at: string;
  mine: boolean;
  helping: boolean;
  poster: string;
  poster_icon: string | null;
  bids: Bid[];
  payment: Payment | null;
}

const PAYMENT_WORDS: Record<Payment['status'], string> = {
  pending: 'Waiting for your wallet',
  submitted: 'Sent, waiting for Solana to confirm',
  confirmed: 'Confirmed',
  failed: 'Didn’t go through',
  expired: 'Expired before it was sent',
};

/** Garden tasks that wallet owners share, bid on and pay for in SOL. */
@Component({
  selector: 'app-tasks-page',
  imports: [Notes],
  templateUrl: './tasks-page.html',
})
export class TasksPage implements OnInit {
  protected readonly api = inject(Api);
  private readonly wallets = inject(Wallets);
  protected readonly session = inject(Session);
  protected readonly work = new Work();
  protected readonly date = date;
  protected readonly sol = sol;
  protected readonly paymentWords = PAYMENT_WORDS;
  protected readonly kinds = [
    { id: 'water', label: 'Water the garden' },
    { id: 'fertilize', label: 'Fertilize the soil' },
    { id: 'trim', label: 'Trim the plants' },
    { id: 'spray', label: 'Spray water or nutrients' },
  ];
  protected readonly statusWords = { open: 'Taking bids', assigned: 'In progress', done: 'Ready to pay', paid: 'Paid', cancelled: 'Cancelled' };

  protected readonly chores = signal<Chore[] | null>(null);
  protected readonly payments = signal<Payment[]>([]);
  protected readonly filter = signal<'all' | 'mine' | 'helping'>('all');
  protected readonly shown = computed(
    () => this.chores()?.filter((c) => this.filter() === 'all' || (this.filter() === 'mine' ? c.mine : c.helping)) ?? [],
  );

  ngOnInit(): void {
    void this.work.run(() => this.reload());
  }

  protected kindLabel(kind: string): string {
    return this.kinds.find((k) => k.id === kind)?.label ?? kind;
  }

  protected myBid(chore: Chore): Bid | undefined {
    return chore.bids.find((bid) => bid.mine);
  }

  protected async post(event: Event): Promise<void> {
    const form = event.target as HTMLFormElement;
    const body = values(readForm(event));
    if (await this.work.run(() => this.change('POST', '/api/chores', body), 'Task posted.')) {
      form.reset();
    }
  }

  protected bid(event: Event, chore: Chore): void {
    const { amount, message } = values(readForm(event));
    void this.work.run(
      () => this.change('PUT', `/api/chores/${chore.id}/bid`, { lamports: toLamports(Number(amount)), message }),
      'Bid placed.',
    );
  }

  protected act(chore: Chore, action: string, message: string): void {
    void this.work.run(() => this.change('POST', `/api/chores/${chore.id}/${action}`), message);
  }

  protected withdraw(chore: Chore): void {
    void this.work.run(() => this.change('DELETE', `/api/chores/${chore.id}/bid`), 'Bid withdrawn.');
  }

  protected pay(chore: Chore): void {
    void this.work.run(async () => {
      const user = this.session.user();
      const wallet = this.wallets.found().find((w) => w.name === user?.wallet_name);
      if (!wallet || !user?.wallet) {
        throw new Error(`${user?.wallet_name ?? 'Your wallet'} isn’t available in this browser. Open it and reload the page.`);
      }
      const account = await this.wallets.connect(wallet, user.wallet);
      const payment = await this.api.request<Payment & { transaction: string }>('POST', `/api/chores/${chore.id}/pay`);
      let signature: string;
      try {
        signature = await this.wallets.send(wallet, account, payment.transaction, payment.network);
      } catch (error) {
        if (error instanceof WalletError) {
          await this.api.request('POST', `/api/sol-payments/${payment.id}/failed`, { code: error.code }).catch(() => null);
          await this.reload();
        }
        throw error;
      }
      await this.settle(payment.id, signature);
    }, 'Paid. The transaction is confirmed and logged.');
  }

  protected check(payment: Payment): void {
    void this.work.run(async () => {
      const latest = await this.api.request<Payment>('GET', `/api/sol-payments/${payment.id}`);
      await this.reload();
      if (latest.status === 'submitted') {
        throw new Error('Solana hasn’t confirmed it yet. Try again in a minute.');
      }
    });
  }

  /** The server checks the amount, sender and recipient on Solana before calling it paid. */
  private async settle(id: string, signature: string): Promise<void> {
    let payment = await this.api.request<Payment>('POST', `/api/sol-payments/${id}/sent`, { signature });
    for (let tries = 0; tries < 20 && payment.status === 'submitted'; tries++) {
      await new Promise((resolve) => setTimeout(resolve, 3000));
      payment = await this.api.request<Payment>('GET', `/api/sol-payments/${id}`);
    }
    await this.reload();
    if (payment.status !== 'confirmed') {
      throw new Error(payment.error ?? 'It was sent, but Solana hasn’t confirmed it yet. Don’t pay again. Check it below in a minute.');
    }
  }

  private async change(method: string, path: string, body?: object): Promise<void> {
    await this.api.request(method, path, body);
    await this.reload();
  }

  private async reload(): Promise<void> {
    const [chores, payments] = await Promise.all([
      this.api.request<Chore[]>('GET', '/api/chores'),
      this.api.request<Payment[]>('GET', '/api/sol-payments'),
    ]);
    this.chores.set(chores);
    this.payments.set(payments);
  }
}
