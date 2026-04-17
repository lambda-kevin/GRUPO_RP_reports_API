class SaintReadRouter:
    """
    Router para manejar la base de datos de solo lectura de Saint (saint)
    y asegurar que las escrituras (Staging) se realicen en la base de datos 'default'.
    """

    SAINT_READ_APPS = {"saint_models", "catalogo_saint"}

    def db_for_read(self, model, **hints):
        """Lecturas de modelos de Saint van a saint."""
        if model._meta.app_label in self.SAINT_READ_APPS:
            return "saint"
        return "default"

    def db_for_write(self, model, **hints):
        """Los modelos Saint externos no se escriben en la replica de lectura."""
        if model._meta.app_label in self.SAINT_READ_APPS:
            return None
        return "default"

    def allow_relation(self, obj1, obj2, **hints):
        """Permite relaciones si uno de los modelos es de Saint."""
        if (
            obj1._meta.app_label in self.SAINT_READ_APPS or
            obj2._meta.app_label in self.SAINT_READ_APPS
        ):
            return True
        return None

    def allow_migrate(self, db, app_label, model_name=None, **hints):
        """No permitir migraciones en la base de datos de Saint."""
        if db == "saint":
            return False
        if app_label in self.SAINT_READ_APPS:
            return False
        return db == "default"
