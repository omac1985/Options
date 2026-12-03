-- A dedicated, least-privilege login for the download job.
-- The password is generated on the machine that runs the job and only its
-- SCRAM verifier (which cannot be used to log in) is put here when applied.
-- Replace :verifier with that value when running this by hand.
create role options_writer with login password :'verifier';
grant usage on schema public to options_writer;
grant select, insert on runs, raw_responses, stock_bars, option_quotes,
      rejected_rows, recommendations, outcomes to options_writer;
grant update (finished_at, status, notes) on runs to options_writer;
grant usage, select on all sequences in schema public to options_writer;

-- Row level security is on for every table; this role gets explicit access.
create policy options_writer_all on runs            for all to options_writer using (true) with check (true);
create policy options_writer_all on raw_responses   for all to options_writer using (true) with check (true);
create policy options_writer_all on stock_bars      for all to options_writer using (true) with check (true);
create policy options_writer_all on option_quotes   for all to options_writer using (true) with check (true);
create policy options_writer_all on rejected_rows   for all to options_writer using (true) with check (true);
create policy options_writer_all on recommendations for all to options_writer using (true) with check (true);
create policy options_writer_all on outcomes        for all to options_writer using (true) with check (true);
