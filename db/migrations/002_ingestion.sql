-- GENERATED from backend/core/migrations/0002_importbatch_importitem.py; DO NOT EDIT.
-- Target PostgreSQL 17; SQL export does not execute on PostgreSQL.
-- Prerequisite: Django auth/contenttypes migrations. Apply with Django migrate, not this mirror.
BEGIN;
--
-- Create model ImportBatch
--
CREATE TABLE "core_importbatch" ("id" uuid NOT NULL PRIMARY KEY, "created_at" timestamp with time zone NOT NULL, "idempotency_key" uuid NOT NULL UNIQUE, "request_sha256" varchar(64) NOT NULL, "namespace" varchar(80) NOT NULL, "request" jsonb NOT NULL, "state" varchar(20) NOT NULL, "actor_id" integer NOT NULL);
--
-- Create model ImportItem
--
CREATE TABLE "core_importitem" ("id" uuid NOT NULL PRIMARY KEY, "created_at" timestamp with time zone NOT NULL, "position" integer NOT NULL CHECK ("position" >= 0), "registry_id" varchar(160) NOT NULL, "original_path" text NOT NULL, "expected_sha256" varchar(64) NOT NULL, "state" varchar(20) NOT NULL, "error_code" varchar(80) NOT NULL, "batch_id" uuid NOT NULL, "evidence_id" uuid NULL, CONSTRAINT "import_batch_position_unique" UNIQUE ("batch_id", "position"), CONSTRAINT "import_result_consistent" CHECK ((("error_code" = '' AND "evidence_id" IS NOT NULL AND "state" = 'registered') OR ("evidence_id" IS NULL AND "state" = 'failed' AND NOT ("error_code" = '')))));
ALTER TABLE "core_importbatch" ADD CONSTRAINT "core_importbatch_actor_id_8c1f4117_fk_auth_user_id" FOREIGN KEY ("actor_id") REFERENCES "auth_user" ("id") DEFERRABLE INITIALLY DEFERRED;
CREATE INDEX "core_importbatch_actor_id_8c1f4117" ON "core_importbatch" ("actor_id");
ALTER TABLE "core_importitem" ADD CONSTRAINT "core_importitem_batch_id_8ab5ccb3_fk_core_importbatch_id" FOREIGN KEY ("batch_id") REFERENCES "core_importbatch" ("id") DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE "core_importitem" ADD CONSTRAINT "core_importitem_evidence_id_1fae7ee5_fk_core_evidence_id" FOREIGN KEY ("evidence_id") REFERENCES "core_evidence" ("id") DEFERRABLE INITIALLY DEFERRED;
CREATE INDEX "core_importitem_batch_id_8ab5ccb3" ON "core_importitem" ("batch_id");
CREATE INDEX "core_importitem_evidence_id_1fae7ee5" ON "core_importitem" ("evidence_id");
COMMIT;
