create table if not exists invoices (
  id bigint generated always as identity primary key,
  file_sha256 text not null unique,           -- same file downloaded again: skipped
  vendor_tax_id text,
  invoice_no text,
  data jsonb not null,
  status text not null check (status in ('ready','needs_review','approved','rejected')),
  reasons text[] not null default '{}',
  approved_by text,
  created_at timestamptz not null default now(),
  check (status <> 'approved' or approved_by is not null)
);
-- Same vendor, same invoice number: only one can be approved.
create unique index if not exists one_approved_invoice on invoices (vendor_tax_id, invoice_no)
  where status = 'approved';
