-- GENERATED from backend/core/migrations/0005_price_draft_revision.py; DO NOT EDIT.
-- Target PostgreSQL 17; SQL export does not execute on PostgreSQL.
-- Prerequisite: Django auth/contenttypes migrations. Apply with Django migrate, not this mirror.
BEGIN;
--
-- Create model PriceDraftRevision
--
CREATE TABLE "core_pricedraftrevision" ("id" uuid NOT NULL PRIMARY KEY, "created_at" timestamp with time zone NOT NULL, "candidate_key" varchar(200) NOT NULL, "revision" integer NOT NULL CHECK ("revision" >= 0), "idempotency_key" uuid NOT NULL, "request" jsonb NOT NULL, "request_sha256" varchar(64) NOT NULL, "snapshot" jsonb NOT NULL, "snapshot_sha256" varchar(64) NOT NULL, "actor_id" integer NOT NULL, "association_id" uuid NOT NULL, "occurrence_id" uuid NOT NULL, "supersedes_id" uuid NULL UNIQUE, CONSTRAINT "draft_source_row_revision_unique" UNIQUE ("occurrence_id", "candidate_key", "revision"), CONSTRAINT "draft_actor_request_unique" UNIQUE ("actor_id", "idempotency_key"), CONSTRAINT "draft_revision_positive" CHECK ("revision" >= 1));
ALTER TABLE "core_pricedraftrevision" ADD CONSTRAINT "core_pricedraftrevision_actor_id_a8bf6511_fk_auth_user_id" FOREIGN KEY ("actor_id") REFERENCES "auth_user" ("id") DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE "core_pricedraftrevision" ADD CONSTRAINT "core_pricedraftrevis_association_id_0e1bdfd4_fk_core_docu" FOREIGN KEY ("association_id") REFERENCES "core_documentlinkrevision" ("id") DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE "core_pricedraftrevision" ADD CONSTRAINT "core_pricedraftrevis_occurrence_id_47cba6a9_fk_core_sour" FOREIGN KEY ("occurrence_id") REFERENCES "core_sourceoccurrence" ("id") DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE "core_pricedraftrevision" ADD CONSTRAINT "core_pricedraftrevis_supersedes_id_97bd9dd8_fk_core_pric" FOREIGN KEY ("supersedes_id") REFERENCES "core_pricedraftrevision" ("id") DEFERRABLE INITIALLY DEFERRED;
CREATE INDEX "core_pricedraftrevision_actor_id_a8bf6511" ON "core_pricedraftrevision" ("actor_id");
CREATE INDEX "core_pricedraftrevision_association_id_0e1bdfd4" ON "core_pricedraftrevision" ("association_id");
CREATE INDEX "core_pricedraftrevision_occurrence_id_47cba6a9" ON "core_pricedraftrevision" ("occurrence_id");
COMMIT;
