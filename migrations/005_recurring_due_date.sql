-- Bills made from recurring rules carry the date they have to be paid, and appear
-- at the start of that month so there is time to save. Income still waits for its day.
-- Run once in the Supabase SQL Editor, after 004_due_date.sql.
-- Replaces the function only; existing rows and the hourly schedule are not modified.
create or replace function public.finance_generate_due(p_user_id text default null)
returns integer language plpgsql security definer set search_path = public, pg_temp as $$
declare
  rule public.recurring_rules%rowtype;
  month_start date;
  due_on date;
  is_bill boolean;
  today date := (now() at time zone 'Asia/Bangkok')::date;
  claimed integer;
  generated integer := 0;
begin
  for rule in select * from public.recurring_rules where active and (p_user_id is null or user_id = p_user_id)
  loop
    is_bill := rule.type <> 'รายรับ';
    month_start := date_trunc('month', rule.start_date)::date;
    while month_start <= today loop
      due_on := month_start + (least(rule.day_of_month, extract(day from (month_start + interval '1 month - 1 day'))::integer) - 1);
      if due_on >= rule.start_date and (is_bill or due_on <= today) then
        insert into public.recurring_occurrences(rule_id, month) values(rule.id, month_start) on conflict do nothing;
        get diagnostics claimed = row_count;
        if claimed = 1 then
          insert into public.transactions(user_id, date, time, type, amount, category, account, note, status, due_date)
          values(rule.user_id, to_char(least(due_on, today), 'DD/MM/YYYY'), '00:00:00', rule.type, rule.amount,
                 rule.category, rule.account, rule.note,
                 case when is_bill then 'ยังไม่จ่าย' else 'จ่ายแล้ว' end,
                 case when is_bill then due_on end);
          generated := generated + 1;
        end if;
      end if;
      month_start := (month_start + interval '1 month')::date;
    end loop;
  end loop;
  return generated;
end;
$$;
revoke all on function public.finance_generate_due(text) from public, anon, authenticated;
grant execute on function public.finance_generate_due(text) to service_role;
