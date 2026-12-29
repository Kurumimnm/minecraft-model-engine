package io.github.kurumimnm.modelengine.engine.model;

/** A model file is malformed. The message says where and why, for the person who made the asset. */
public final class ModelFormatException extends Exception {
    public ModelFormatException(String message) {
        super(message);
    }
}
