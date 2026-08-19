# Kavala — Premium WhereAt build

This version is the paid build. It uses the same Supabase database schema as Alexandropouli and includes Stripe Premium at $3.99/month.

## Included
- index.html — frontend
- app.py — Flask + Stripe backend
- stripe_premium.sql — shared database schema/migration
- requirements.txt
- .env.example

## Important
Configure Stripe secrets only in environment variables. Never put them in index.html.

Run the shared SQL migration in Supabase once for the database. Both Kavala and Alexandropouli use that same database.
