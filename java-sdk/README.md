# Java activity SDK

Implement `MinaActivity`, package it as a Java 17 JAR, and configure a Java worker command on a Java activity. The runtime exchanges one JSON object per invocation, so the worker can be independently deployed or replaced.

The SDK interface and echo example use Java's standard library. If your worker uses a JSON library, declare and maintain that dependency in the worker's own build.
