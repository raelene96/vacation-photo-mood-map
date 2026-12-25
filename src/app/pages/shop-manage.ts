import { Component, computed, inject, OnInit, signal } from '@angular/core';

import { Product, ShopCard } from '../album';
import { Api } from '../api';
import { Notes } from '../notes';
import { Order, ORDER_WORDS, Ticket } from '../orders';
import { date, dollars, readForm, toCents, values, Work } from '../ui';

interface MyShop extends ShopCard {
  payments: {
    provider: 'stripe' | 'square' | null;
    test_mode: boolean;
    key_ending: string | null;
    webhook_secret_saved: boolean;
    webhook_urls: { stripe: string; square: string };
  };
  tracking_ready: boolean;
}

/** Where a craft shop manages products, invoices, payments and contact details. */
@Component({
  selector: 'app-shop-manage',
  imports: [Notes],
  templateUrl: './shop-manage.html',
})
export class ShopManage implements OnInit {
  protected readonly api = inject(Api);
  protected readonly work = new Work();
  protected readonly orderWords = ORDER_WORDS;
  protected readonly date = date;
  protected readonly dollars = dollars;

  protected readonly shop = signal<MyShop | null>(null);
  protected readonly orders = signal<Order[]>([]);
  protected readonly editing = signal('');
  protected readonly confirming = signal('');
  protected readonly provider = signal<'stripe' | 'square'>('stripe');
  protected readonly link = computed(() => `${location.origin}${location.pathname}#shop=${this.shop()?.slug}`);
  protected readonly carriers = [
    { id: 'usps', name: 'USPS' },
    { id: 'ups', name: 'UPS' },
    { id: 'fedex', name: 'FedEx' },
    { id: 'dhl_express', name: 'DHL Express' },
  ];

  ngOnInit(): void {
    void this.work.run(async () => {
      await this.reload();
      this.provider.set(this.shop()?.payments.provider ?? 'stripe');
    });
  }

  protected copyLink(): void {
    void this.work.run(() => navigator.clipboard.writeText(this.link()), 'Shop link copied.');
  }

  protected async addProduct(event: Event): Promise<void> {
    const element = event.target as HTMLFormElement;
    const form = readForm(event);
    const { price, shipping } = values(form);
    form.delete('price');
    form.delete('shipping');
    form.set('price_cents', String(toCents(price)));
    form.set('shipping_cents', String(toCents(shipping)));
    if (await this.work.run(() => this.change('POST', '/api/shop/products', form), 'Product added.')) {
      element.reset();
    }
  }

  protected saveProduct(event: Event, product: Product): void {
    const { title, description, price, shipping, stock } = values(readForm(event));
    void this.work.run(async () => {
      await this.edit(product, {
        title,
        description,
        price_cents: toCents(price),
        shipping_cents: toCents(shipping),
        stock: Number(stock),
      });
      this.editing.set('');
    }, 'Product saved.');
  }

  protected setListed(product: Product, listed: boolean): void {
    void this.work.run(() => this.edit(product, { listed }), listed ? 'Product is back in the shop.' : 'Product hidden.');
  }

  protected deleteProduct(product: Product): void {
    void this.work.run(() => this.change('DELETE', `/api/shop/products/${product.id}`), 'Product deleted.');
  }

  protected ship(event: Event, order: Order): void {
    const form = readForm(event);
    if (!(form.get('proof') as File).size) {
      form.delete('proof');
    }
    void this.work.run(() => this.change('POST', `/api/shop/orders/${order.id}/ship`, form), 'Marked as shipped.');
  }

  protected refund(order: Order): void {
    void this.work.run(async () => {
      await this.change('POST', `/api/shop/orders/${order.id}/refund`);
      this.confirming.set('');
    }, 'Refund started.');
  }

  protected decide(event: Event, ticket: Ticket): void {
    const approve = ((event as SubmitEvent).submitter as HTMLButtonElement).value === 'yes';
    const { reply = '' } = values(readForm(event));
    void this.work.run(
      () => this.change('POST', `/api/shop/tickets/${ticket.id}`, { approve, reply }),
      approve ? 'Refund approved.' : 'Request declined.',
    );
  }

  protected savePayments(event: Event): void {
    const body = values(readForm(event));
    void this.work.run(
      () => this.change('PUT', '/api/shop/payments', { ...body, provider: this.provider(), test: body['test'] === 'on' }),
      'Payments are set up.',
    );
  }

  protected removePayments(): void {
    void this.work.run(() => this.change('DELETE', '/api/shop/payments'), 'Payment keys removed.');
  }

  protected saveContact(event: Event): void {
    const body = values(readForm(event));
    void this.work.run(() => this.change('PUT', '/api/shop', body), 'Details saved.');
  }

  private edit(product: Product, changes: Partial<Product>): Promise<void> {
    const { id, image, ...current } = product;
    return this.change('PUT', `/api/shop/products/${id}`, { ...current, ...changes });
  }

  private async change(method: string, path: string, body?: FormData | object): Promise<void> {
    await this.api.request(method, path, body);
    await this.reload();
  }

  private async reload(): Promise<void> {
    const [shop, orders] = await Promise.all([
      this.api.request<MyShop>('GET', '/api/shop'),
      this.api.request<Order[]>('GET', '/api/shop/orders'),
    ]);
    this.shop.set(shop);
    this.orders.set(orders);
  }
}
