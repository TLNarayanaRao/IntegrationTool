CREATE TABLE sites(id INTEGER PRIMARY KEY, region TEXT);
CREATE TABLE inventory(sku TEXT, site_id INTEGER, qty INTEGER);
INSERT INTO sites VALUES (1,'west'),(2,'east');
INSERT INTO inventory VALUES ('A',1,3),('A',1,4),('A',2,1);
