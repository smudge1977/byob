.PHONY: serve build

serve:
	hugo server --source site --buildDrafts --port 1313

build:
	hugo --source site --minify --cleanDestinationDir
