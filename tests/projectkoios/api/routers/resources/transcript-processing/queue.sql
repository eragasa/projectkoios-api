BEGIN TRANSACTION;
CREATE TABLE documents (
            source_sha256 TEXT PRIMARY KEY,
            source_byte_size INTEGER NOT NULL,
            source_id TEXT NOT NULL,
            transcript_id TEXT NOT NULL,
            page_count INTEGER NOT NULL
        );
INSERT INTO "documents" VALUES('aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',15,'source-1','transcript-1',3);
CREATE TABLE pages (
            source_sha256 TEXT NOT NULL,
            page_index INTEGER NOT NULL,
            page_id TEXT NOT NULL,
            printed_page_label TEXT,
            native_text_sha256 TEXT NOT NULL,
            native_text_utf8_bytes INTEGER NOT NULL,
            native_text_characters INTEGER NOT NULL,
            status TEXT NOT NULL,
            attempts INTEGER NOT NULL,
            chosen_source TEXT,
            composed_text_sha256 TEXT,
            output_relative_path TEXT,
            error_code TEXT,
            updated_unix_seconds INTEGER NOT NULL,
            PRIMARY KEY (source_sha256, page_index)
        );
INSERT INTO "pages" VALUES('aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',0,'page-1','i','fe7cfdb8bfa02414fe8cd4c958955b13805c3cd15de014c3e41404c3ef59b187',17,17,'succeeded',1,'native','08e68d82a6ac6ec2bea32a24b721a3499048ab24493d55669f2723c0272e9603','objects/aa/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/pages/page-0001',NULL,1700000000);
INSERT INTO "pages" VALUES('aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',2,'page-3','1','f6be67bb872b557e0d4543ccf265c4df1365e23fdcb4e5b7996fa52f6c65dd59',17,17,'succeeded',1,'ollama','18aaed53090a14bdf87ad206be9cedd0efc59d99374e3d15b327ef958a1322a3','objects/aa/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/pages/page-0003',NULL,1700000002);
CREATE TABLE run_queue (
            source_sha256 TEXT PRIMARY KEY,
            priority INTEGER NOT NULL UNIQUE,
            source_relative_path TEXT NOT NULL UNIQUE
        );
INSERT INTO "run_queue" VALUES('aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',1,'textbooks/example.pdf');
COMMIT;
