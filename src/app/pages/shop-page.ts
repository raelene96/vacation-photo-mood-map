import { Component, effect, inject, input, output, signal, untracked } from '@angular/core';

import { ShopCard } from '../album';
import { Api } from '../api';
import { Notes } from '../notes';
import { Order, ORDER_WORDS } from '../orders';
import { ProductList } from '../product-list';
import { ShopContact } from '../shop-contact';
import { date, dollars, Work } from '../ui';

interface PublicShop extends ShopCard {
  icon: string | null;
  mine: boolean;
}
interface SoldItem {
  title: string;
  image: string;
  details: Order | null;
}

/** A shop's shareable page, and its page of past sold items. */
@Component({
  selector: 'app-shop-page',
  imports: [Notes, ProductList, ShopContact],
  template: `
    <section class="page" aria-labelledby="shop-title">
      <app-notes [work]="work" />
      @if (shop(); as open) {
        <div class="cluster">
          <img class="avatar avatar--large" [src]="api.src(open.icon ?? '/api/icon')" alt="" />
          <div>
            <p class="label">{{ sold() ? 'Past sold items' : 'Shop' }}</p>
            <h1 id="shop-title">{{ open.business_name }}</h1>
            @if (sold()) {
              <a [href]="'#shop=' + slug()">Back to the shop</a>
            } @else {
              <a [href]="'#sold=' + slug()" data-testid="link-sold">Past sold items</a>
            }
          </div>
        </div>
        @if (sold()) {
          <p class="muted">Prices and shipping only show to the customer and the shop.</p>
          <ul class="cards">
            @for (item of items(); track $index) {
              <li class="box" data-testid="card-sold">
                <img [src]="api.src(item.image)" [alt]="item.title" loading="lazy" />
                <h2>{{ item.title }}</h2>
                @if (item.details; as order) {
                  <p>{{ dollars(order.price_cents) }} + {{ dollars(order.shipping_cents) }} shipping</p>
                  <p class="muted">#{{ order.number }}, {{ words[order.status] }}, paid {{ date(order.paid_at) }}</p>
                  @if (order.tracking_url) {
                    <a [href]="order.tracking_url" target="_blank" rel="noopener noreferrer">Track with {{ order.carrier }}</a>
                  }
                  @if (order.ship_to) {
                    <p class="muted">{{ order.ship_to }}</p>
                  }
                }
              </li>
            } @empty {
              <li class="muted">Nothing has been sold yet.</li>
            }
          </ul>
        } @else {
          <app-shop-contact [shop]="open" />
          <app-product-list [shop]="open" [mine]="open.mine" (signIn)="signIn.emit()" />
        }
      }
    </section>
  `,
})
export class ShopPage {
  readonly slug = input.required<string>();
  readonly sold = input(false);
  /** Set when the buyer has just come back from checkout. */
  readonly order = input('');
  readonly signIn = output<void>();

  protected readonly api = inject(Api);
  protected readonly work = new Work();
  protected readonly words = ORDER_WORDS;
  protected readonly date = date;
  protected readonly dollars = dollars;
  protected readonly shop = signal<PublicShop | null>(null);
  protected readonly items = signal<SoldItem[]>([]);

  constructor() {
    effect(() => {
      const [slug, sold, order] = [this.slug(), this.sold(), this.order()];
      untracked(() => void this.load(slug, sold, order));
    });
  }

  private async load(slug: string, sold: boolean, order: string): Promise<void> {
    this.shop.set(null);
    await this.work.run(async () => {
      this.shop.set(await this.api.request('GET', `/api/shops/${encodeURIComponent(slug)}`));
      if (sold) {
        this.items.set((await this.api.request<{ items: SoldItem[] }>('GET', `/api/shops/${encodeURIComponent(slug)}/sold`)).items);
      }
    });
    if (order && !this.work.error()) {
      await this.work.run(async () => {
        const { status } = await this.api.request<{ status: string }>('POST', `/api/purchases/${encodeURIComponent(order)}/check`);
        if (status === 'cancelled' || status === 'missing') {
          throw new Error('That checkout wasn’t finished, so nothing was charged.');
        }
        if (status === 'pending') {
          throw new Error('Your payment isn’t confirmed yet. If you paid, it will show under Your orders in a few minutes.');
        }
      }, 'Thank you. Your order is paid, and you can follow it under Your orders.');
      history.replaceState(null, '', `#shop=${slug}`);
    }
  }
}
