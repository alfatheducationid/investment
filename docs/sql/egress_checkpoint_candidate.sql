-- Candidate only. Apply after isolated integration test, not on production
-- before the release gate. Service role has existing jobs write permission.
create or replace function public.investment_checkpoint_write(p_job_name text,p_checkpoint jsonb)
returns boolean
language plpgsql
security invoker
set search_path = ''
as $function$
declare persisted jsonb;
begin
 if p_job_name is null or length(p_job_name)=0 or p_checkpoint is null then
   raise exception 'invalid checkpoint';
 end if;
 insert into public.jobs(job_name,checkpoint,updated_at)
 values(p_job_name,p_checkpoint,pg_catalog.now())
 on conflict(job_name) do update set checkpoint=excluded.checkpoint,updated_at=excluded.updated_at
 returning checkpoint into persisted;
 return persisted is not distinct from p_checkpoint;
end;
$function$;
revoke all on function public.investment_checkpoint_write(text,jsonb) from public, anon, authenticated;
grant execute on function public.investment_checkpoint_write(text,jsonb) to service_role;
