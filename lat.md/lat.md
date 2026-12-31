# scholar-scraper

Turn a publisher URL into a candidate article with a coverage label and capture method.

## Operating rule

An HTTP response can contain a challenge or a preview. Compare the returned title and identifier before accepting the body. Preserve abstract coverage when only the abstract is available.

Start at [[src/scholar_scraper/pipeline.py#scrape_article]]. See the [system handbook](https://wikip-co.github.io/wikip-research-project/) for handoffs and [component diagrams](https://github.com/wikip-co/scholar-scraper/tree/main/docs/diagrams) for the local flow.

## Verification

Compare extracted text with a fixture before changing backend order. A final backend label does not count earlier attempts.

Follow [[tests/test_pipeline.py]] for the corresponding check or workflow.

## Explore

Trace one operation across the commands and the component diagrams.

- [[operation|Retrieve and identify a paper]]
- [[diagrams|Architecture and behavior]]
- [All components](https://wikip-co.github.io/wikip-research-project/repositories/)
