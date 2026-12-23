# BTB lives outside Edition and links to codes by digits only

A Bağlayıcı Tarife Bilgisi is an official ruling that outlives any one Cetvel Sürümü, while `Node` rows are rebuilt per `Edition`. So a BTB is stored on its own, keyed by its BTB number, with its cited GTİPs as plain digit strings, not as foreign keys to `Node`. It is not versioned with an edition and not part of `publish_edition` or its rollback. The page finds a code's BTBs by looking up the code it is showing in the Geçerli Sürüm.

A BTB that cites a code missing from the Geçerli Sürüm stays stored and appears nowhere until the code exists again; it is never moved to a parent or a similar code. The alternative, a per-edition foreign key, would have copied or orphaned every BTB each year and tied the sync to publishing.
