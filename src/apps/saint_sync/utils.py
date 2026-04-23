import functools
import time

def retry_saint_connection(max_retries=3, delay=30):
    """
    Decorador para reintentar la conexión con Saint en caso de fallos (VPN, micro-cortes, etc).
    """
    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            last_exception = None
            for i in range(max_retries):
                try:
                    return func(*args, **kwargs)
                except Exception as e:
                    last_exception = e
                    # Usamos print porque el self.stdout de Command no está disponible aquí directamente si se usa fuera
                    print(f"Intento {i+1}/{max_retries} fallido: {e}. Reintentando en {delay}s...")
                    time.sleep(delay)
            raise last_exception
        return wrapper
    return decorator
