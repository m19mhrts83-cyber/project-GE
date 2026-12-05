-- 511 が重複と共通枠を確認してから予約するまでを一つのトランザクションにする。
create or replace function public.enqueue_gate_inquiry(
  p_deal uuid, p_payload jsonb, p_auto boolean, p_day integer, p_week integer
) returns jsonb language plpgsql security invoker set search_path = public as $$
declare
  job uuid;
  d public.kurashift_re_deals%rowtype;
  today date := (now() at time zone 'Asia/Tokyo')::date;
  d_count integer;
  w_count integer;
  trial boolean := p_payload->>'confirm_source' = 'gate_114_detached_trial';
begin
  perform pg_advisory_xact_lock(hashtext('511:inquiry:quota'));
  select * into strict d from public.kurashift_re_deals where id = p_deal for update;
  select id into job from public.kurashift_jobs
    where job_type = 're_deal_inquiry_send' and status in ('queued','running','succeeded')
      and (payload->>'deal_id' = p_deal::text or ((trial or created_by = 'property_gate_trial') and nullif(d.property_fingerprint,'') is not null
           and exists (select 1 from public.kurashift_re_deals other
                       where other.property_fingerprint = d.property_fingerprint
                         and other.id::text = payload->>'deal_id'))) limit 1;
  if job is not null then
    return jsonb_build_object('ok', true, 'skipped', 'job_exists', 'job_id', job);
  end if;
  if d.inquiry_status in ('sending','awaiting_reply','has_reply') or
     (p_auto and (d.summary_json->'property_gate'->>'decision' in ('no','yes','sent')
                  or lower(d.source) = 'orca' or lower(d.summary_json->>'research_source') = 'orca'
                  or lower(d.summary_json->>'source') = 'orca')) then
    return jsonb_build_object('ok', true, 'skipped', 'already_active');
  end if;
  if p_auto then
    select count(*) filter (where created_at >= (today::timestamp at time zone 'Asia/Tokyo')), count(*)
      into d_count, w_count from public.kurashift_jobs
      where job_type = 're_deal_inquiry_send' and status in ('queued','running','succeeded')
        and created_at >= (date_trunc('week', today::timestamp) at time zone 'Asia/Tokyo');
    if d_count >= p_day or w_count >= p_week then
      return jsonb_build_object('ok', true, 'skipped', case when d_count >= p_day then 'daily_cap' else 'weekly_cap' end);
    end if;
  end if;
  insert into public.kurashift_jobs(job_type, title, payload, created_by)
    values ('re_deal_inquiry_send', '511 第一問合せ', p_payload,
            case when trial then 'property_gate_trial' else 'property_gate' end) returning id into job;
  -- 試行の予約は当日限り。失効時も114が再判定できるよう、実送信まで案件を進めない。
  if not trial then
    update public.kurashift_re_deals set inquiry_status='sending', updated_at=now(),
      summary_json=coalesce(summary_json, '{}'::jsonb) || jsonb_build_object(
        'inquiry_status','sending','property_gate',coalesce(summary_json->'property_gate','{}'::jsonb)
        || jsonb_build_object('decision','yes','at',now(),'source',p_payload->>'confirm_source'))
      where id=p_deal;
  end if;
  return jsonb_build_object('ok',true,'job_id',job);
end $$;
revoke all on function public.enqueue_gate_inquiry(uuid,jsonb,boolean,integer,integer) from public, anon, authenticated;
grant execute on function public.enqueue_gate_inquiry(uuid,jsonb,boolean,integer,integer) to service_role;
