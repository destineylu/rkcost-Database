-- GENERATED from backend/core/migrations/0003_extractionsnapshot.py; DO NOT EDIT.
-- Target PostgreSQL 17; SQL export does not execute on PostgreSQL.
-- Prerequisite: Django auth/contenttypes migrations. Apply with Django migrate, not this mirror.
BEGIN;
--
-- Create model ExtractionSnapshot
--
CREATE TABLE "core_extractionsnapshot" ("id" uuid NOT NULL PRIMARY KEY, "created_at" timestamp with time zone NOT NULL, "input_sha256" varchar(64) NOT NULL, "parser_version" varchar(100) NOT NULL, "state" varchar(20) NOT NULL, "payload" jsonb NOT NULL, "payload_sha256" varchar(64) NOT NULL, "occurrence_id" uuid NOT NULL, CONSTRAINT "extraction_input_parser_unique" UNIQUE ("occurrence_id", "input_sha256", "parser_version"));
ALTER TABLE "core_extractionsnapshot" ADD CONSTRAINT "core_extractionsnaps_occurrence_id_db4bf7f2_fk_core_sour" FOREIGN KEY ("occurrence_id") REFERENCES "core_sourceoccurrence" ("id") DEFERRABLE INITIALLY DEFERRED;
CREATE INDEX "core_extractionsnapshot_occurrence_id_db4bf7f2" ON "core_extractionsnapshot" ("occurrence_id");
COMMIT;
