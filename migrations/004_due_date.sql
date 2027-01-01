-- When an unpaid bill has to be paid (chosen by the user, optional).
-- Run once in the Supabase SQL Editor before deploying the backend that writes due_date.
-- Existing rows are not modified; bills without a date count as due at month end.
begin;
alter table public.transactions
  add column if not exists due_date date;
commit;
