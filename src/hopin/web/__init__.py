"""The request's language, the routes that answer the page, health, the ICE server list and the TURN provider adapter.

webauth's page shell reads the page build once at start and serves its files at `/_app`: it caches the immutable files
`private, max-age=31536000, immutable` on their successful answers only, because the files are behind the session gate,
and revalidates every other file. The exceptions are the files the built sign-in pages and their stylesheets name, which
are served the same line to anyone. The page's own stylesheet (`hopin.css`) and icon are part of that build, imported by
the root layout, so they carry a content hash in their name and a release that changes them is fetched by its new name.
No file is served under a fixed name, because an edge cache may store such a file beyond its `no-cache`.
"""
