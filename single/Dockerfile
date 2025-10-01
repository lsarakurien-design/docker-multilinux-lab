FROM ubuntu:latest
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
      ca-certificates curl iproute2 iputils-ping net-tools gnupg lsb-release \
      nano sudo && \
    rm -rf /var/lib/apt/lists/*
RUN useradd -ms /bin/bash student && echo "student ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/student
WORKDIR /work
USER student
CMD ["bash", "-lc", "echo 'Container ready'; tail -f /dev/null"]
