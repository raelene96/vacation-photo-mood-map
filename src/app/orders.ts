/** Orders are invoices for the shop and purchases for the buyer. */
export interface Ticket {
  id: string;
  reason: string;
  status: 'open' | 'approved' | 'declined';
  reply: string;
  decided_by: string | null;
  created_at: string;
}

export interface Order {
  id: string;
  number: number;
  title: string;
  image: string;
  price_cents: number;
  shipping_cents: number;
  status: 'paid' | 'shipped' | 'delivered' | 'received' | 'refunding' | 'refunded';
  created_at: string;
  paid_at: string | null;
  ship_by: string | null;
  shipped_at: string | null;
  delivered_at: string | null;
  dispute_deadline: string | null;
  received_at: string | null;
  refunded_at: string | null;
  refund_reason: string | null;
  refund_error: string | null;
  carrier: string | null;
  tracking_number: string | null;
  tracking_url: string | null;
  tracking_status: string | null;
  ship_to: string | null;
  tickets: Ticket[];
  shop_slug: string;
  shop_name: string;
}

export const ORDER_WORDS: Record<Order['status'], string> = {
  paid: 'Paid, waiting to ship',
  shipped: 'Shipped',
  delivered: 'Delivered',
  received: 'Received',
  refunding: 'Refund in progress',
  refunded: 'Refunded',
};
