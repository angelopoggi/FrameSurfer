# Photo service roadmap

## Current contract

The worker calls `surfer.services.download(tv)` outside database transactions. Each registered service returns a saved PhotoModel. Transfer verification, TV power checks, upload receipts and cleanup stay in the worker. A TV uses one service at a time.

Curated museums uses reviewed object IDs from [The Met](https://www.metmuseum.org/policies/image-resources), [Cleveland](https://www.clevelandart.org/open-access-api) and the [Rijksmuseum](https://data.rijksmuseum.nl/docs/search/). Add works in `surfer/museums.py` after checking artist, title, source page, reproduction rights, JPEG dimensions and visual quality. Check the entire image for borders and watermarks. Keep at least two usable works per collection. Record source changes in the pull request.

## Next milestones

1. **Separate discovery from storage.** Move bounded HTTP, image encoding and provider errors out of Commons into shared modules. Define a typed candidate with a stable namespaced ID, title, artist, institution, license, attribution URL and a method to retrieve validated image bytes. Port Commons and museums while preserving existing IDs. Verify rotation history still prevents repeats.
2. **Expand the museum catalog.** Pilot the [Art Institute of Chicago](https://api.artic.edu/docs/) with a small reviewed Impressionist set. Catalog access succeeded but IIIF image downloads returned HTTP 403 in testing. Verify supported image access from a household connection before enabling. Require public-domain metadata, a matching record ID and a trusted image host. Track quota deadlines per institution so one outage leaves other selected museums available.
3. **Add a household collection.** Mount a user-selected directory read-only in the worker. Index allowed JPEGs by content hash. Reject symlinks, oversized images and paths outside the mount. Let owners select albums. Test that deleting a managed copy leaves the original untouched.
4. **Evaluate authenticated services.** Review terms for local caching, TV display, attribution, download reporting and deletion before choosing a provider. Mount credentials as restricted secrets referenced by Provider.secret_ref. Add credential checks, rotation instructions and distinct handling for denied access and rate limits.

## Release checks for each service

- Register a fixed adapter and seed the provider with a migration. Preserve existing TV settings. Expose only valid service options and explain required credentials.
- Limit remote requests to approved HTTPS hosts with redirects disabled, bounded timeouts and byte and pixel caps. Respect Retry-After. Keep credentials and signed URLs out of logs.
- Test malformed metadata, missing rights, empty collections, duplicate IDs, quota responses and failures before TV writes. Add fixtures to the explicit Compose test list.
- Run the isolated smoke suite and a live download check without a TV. Confirm attribution on Photos. Pilot on one opted-in TV before wider rollout. Roll back by switching that TV to its previous service and retaining its photo history.
