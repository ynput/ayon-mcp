VERSION=$(shell python3 -c "content={};f=open('$(CURDIR)/../../package.py');exec(f.read(),content);f.close();print(content['services_version'])")
BASE_NAME := ayon-mcp
IMAGE := ynput/$(BASE_NAME):$(VERSION)
LATEST := ynput/$(BASE_NAME):latest

build:
	docker build -t $(IMAGE) -t $(LATEST) .

dist:
	docker push $(IMAGE)
	docker push $(LATEST)

clean:
	docker rmi $(IMAGE) $(LATEST)
