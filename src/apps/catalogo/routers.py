class SaintDatabaseRouter:
    """
    Enruta modelos de saint_models.py a la BD 'saint'.
    Bloquea TODA escritura sobre saint.
    """

    SAINT_APP_LABELS = {"catalogo_saint"}

    def db_for_read(self, model, **hints):
        if model._meta.app_label in self.SAINT_APP_LABELS:
            return "saint"
        return "default"

    def db_for_write(self, model, **hints):
        if model._meta.app_label in self.SAINT_APP_LABELS:
            raise Exception(
                "BLOQUEADO: intento de escritura en la BD de Saint. "
                "Saint es solo lectura. Revisar el codigo."
            )
        return "default"

    def allow_migrate(self, db, app_label, model_name=None, **hints):
        if app_label in self.SAINT_APP_LABELS:
            return False
        return db == "default"