-- সম্মিলিত প্রয়াস Version 7.2.1 migration
-- Adds the receiving account/number ("যে নম্বরে টাকা পাঠিয়েছেন") to payment requests.
-- Safe to re-run. (Requires v7.2.0 migration to have been run first.)
alter table public.payment_requests add column if not exists to_account text;
