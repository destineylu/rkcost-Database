-- GENERATED from backend/core/migrations/0004_catalog_links.py; DO NOT EDIT.
-- Target PostgreSQL 17; SQL export does not execute on PostgreSQL.
-- Prerequisite: Django auth/contenttypes migrations. Apply with Django migrate, not this mirror.
BEGIN;
--
-- Create model CatalogChange
--
CREATE TABLE "core_catalogchange" ("id" uuid NOT NULL PRIMARY KEY, "created_at" timestamp with time zone NOT NULL, "idempotency_key" uuid NOT NULL UNIQUE, "request_sha256" varchar(64) NOT NULL, "operation" varchar(20) NOT NULL, "reason" text NOT NULL, "request" jsonb NOT NULL, "actor_id" integer NOT NULL, "reverts_id" uuid NULL UNIQUE);
--
-- Create model DocumentLinkRevision
--
CREATE TABLE "core_documentlinkrevision" ("id" uuid NOT NULL PRIMARY KEY, "created_at" timestamp with time zone NOT NULL, "revision" integer NOT NULL CHECK ("revision" >= 0), "relation_kind" varchar(50) NOT NULL, "state" varchar(20) NOT NULL, "reasoning" jsonb NOT NULL, "evidence_ids" jsonb NOT NULL, "change_id" uuid NOT NULL, "cluster_id" uuid NULL, "contract_id" uuid NULL, "occurrence_id" uuid NOT NULL, "supersedes_id" uuid NULL UNIQUE, CONSTRAINT "document_link_revision_unique" UNIQUE ("occurrence_id", "revision"), CONSTRAINT "document_link_revision_positive" CHECK ("revision" >= 1), CONSTRAINT "confirmed_link_has_contract" CHECK ((NOT ("state" = 'confirmed') OR ("cluster_id" IS NOT NULL AND "contract_id" IS NOT NULL))), CONSTRAINT "unknown_link_no_target" CHECK ((NOT ("state" = 'unknown') OR ("cluster_id" IS NULL AND "contract_id" IS NULL))));
ALTER TABLE "core_catalogchange" ADD CONSTRAINT "core_catalogchange_actor_id_20478e97_fk_auth_user_id" FOREIGN KEY ("actor_id") REFERENCES "auth_user" ("id") DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE "core_catalogchange" ADD CONSTRAINT "core_catalogchange_reverts_id_ca6b3004_fk_core_catalogchange_id" FOREIGN KEY ("reverts_id") REFERENCES "core_catalogchange" ("id") DEFERRABLE INITIALLY DEFERRED;
CREATE INDEX "core_catalogchange_actor_id_20478e97" ON "core_catalogchange" ("actor_id");
ALTER TABLE "core_documentlinkrevision" ADD CONSTRAINT "core_documentlinkrev_change_id_864f550f_fk_core_cata" FOREIGN KEY ("change_id") REFERENCES "core_catalogchange" ("id") DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE "core_documentlinkrevision" ADD CONSTRAINT "core_documentlinkrev_cluster_id_65162f7d_fk_core_case" FOREIGN KEY ("cluster_id") REFERENCES "core_casecluster" ("id") DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE "core_documentlinkrevision" ADD CONSTRAINT "core_documentlinkrev_contract_id_b16e3140_fk_core_cont" FOREIGN KEY ("contract_id") REFERENCES "core_contractversion" ("id") DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE "core_documentlinkrevision" ADD CONSTRAINT "core_documentlinkrev_occurrence_id_b82598d2_fk_core_sour" FOREIGN KEY ("occurrence_id") REFERENCES "core_sourceoccurrence" ("id") DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE "core_documentlinkrevision" ADD CONSTRAINT "core_documentlinkrev_supersedes_id_4875fb13_fk_core_docu" FOREIGN KEY ("supersedes_id") REFERENCES "core_documentlinkrevision" ("id") DEFERRABLE INITIALLY DEFERRED;
CREATE INDEX "core_documentlinkrevision_change_id_864f550f" ON "core_documentlinkrevision" ("change_id");
CREATE INDEX "core_documentlinkrevision_cluster_id_65162f7d" ON "core_documentlinkrevision" ("cluster_id");
CREATE INDEX "core_documentlinkrevision_contract_id_b16e3140" ON "core_documentlinkrevision" ("contract_id");
CREATE INDEX "core_documentlinkrevision_occurrence_id_b82598d2" ON "core_documentlinkrevision" ("occurrence_id");
COMMIT;
