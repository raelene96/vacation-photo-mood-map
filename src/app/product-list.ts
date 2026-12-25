import { Component, inject, input, output, signal } from '@angular/core';

import { Product, ShopCard } from './album';
import { Api } from './api';
import { Notes } from './notes';
import { Session } from './session';
import { dollars, Work } from './ui';

/** Products with a purchase button, used on shop pages and on a shop's shared albums. */
@Component({
  selector: 'app-product-list',
  imports: [Notes],
  template: `
    @if (shop().test_mode && shop().can_buy) {
      <p class="message">This shop is in test mode, so purchases aren’t real.</p>
    }
    <app-notes [work]="work" />
    <ul class="cards">
      @for (product of shop().products; track product.id) {
        <li class="box" data-testid="card-product">
          <img [src]="api.src(product.image)" [alt]="product.title" loading="lazy" />
          <div>
            <h3>{{ product.title }}</h3>
            @if (product.description) {
              <p class="muted">{{ product.description }}</p>
            }
          </div>
          <p>
            <strong>{{ dollars(product.price_cents) }}</strong>
            <span class="muted">{{ product.shipping_cents ? ' + ' + dollars(product.shipping_cents) + ' shipping' : ' with free shipping' }}</span>
          </p>
          @if (!product.stock) {
            <p class="muted">Sold out</p>
          } @else if (!shop().can_buy) {
            <p class="muted">Contact the shop to buy this.</p>
          } @else if (!mine()) {
            <button type="button" class="btn btn--primary" [disabled]="work.busy()" (click)="buy(product)" data-testid="button-buy">
              {{ opening() === product.id ? 'Opening checkout…' : session.user() ? 'Buy' : 'Sign in to buy' }}
            </button>
          }
        </li>
      } @empty {
        <li class="muted">No products yet.</li>
      }
    </ul>
  `,
  styles: `
    :host {
      display: grid;
      gap: var(--space-4);
    }
  `,
})
export class ProductList {
  readonly shop = input.required<ShopCard>();
  readonly mine = input(false);
  readonly signIn = output<void>();

  protected readonly api = inject(Api);
  protected readonly session = inject(Session);
  protected readonly dollars = dollars;
  protected readonly work = new Work();
  protected readonly opening = signal('');

  protected buy(product: Product): void {
    if (!this.session.user()) {
      this.signIn.emit();
      return;
    }
    this.opening.set(product.id);
    void this.work
      .run(async () => {
        const { checkout_url } = await this.api.request<{ checkout_url: string }>('POST', `/api/products/${product.id}/buy`);
        location.assign(checkout_url);
      })
      .then((left) => left || this.opening.set(''));
  }
}
