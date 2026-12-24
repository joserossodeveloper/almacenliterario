import io
import json
from datetime import timedelta
from unittest import mock

from django.core import mail
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from anuncios.models import Anuncio
from catalogo import enlaces, feeds, servicios
from cuentas.models import Entrada, Historial, Notificacion, Usuario

from .models import Aviso, BusquedaFallida, Etiqueta, Genero, Grupo, Lanzamiento, Lista, Novela, Persona, Resena


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.ana = Usuario.objects.create_user("ana", "ana@example.com", "clave-larga-1")
        self.beto = Usuario.objects.create_user("beto", "beto@example.com", "clave-larga-2")
        self.jefa = Usuario.objects.create_superuser("jefa", "jefa@example.com", "clave-larga-3")
        self.grupo = Grupo.objects.create(nombre="Linterna")
        self.n = Novela.objects.create(titulo="Corazón de sal", sinopsis="Una sinopsis.")
        self.caps = [Lanzamiento.objects.create(
            novela=self.n, grupo=self.grupo, capitulo=c, url=f"https://example.com/{c}")
            for c in (1, 2, 3)]

    def estante(self, **datos):
        return self.client.post(reverse("estante_guardar", args=[self.n.slug]), datos)


class Paginas(TestCase):
    """Recorre el sitio entero con los datos de demostración."""

    @classmethod
    def setUpTestData(cls):
        with override_settings(DEBUG=True):
            call_command("datos_demo", verbosity=0)
        cls.jefa = Usuario.objects.create_superuser("jefa", "j@example.com", "clave-larga-3")

    def rutas(self):
        n = Novela.objects.first()
        fijas = ["inicio", "generos", "manifiesto", "explorar", "clasificacion", "grupos", "listas", "aviso", "privacidad",
                 "condiciones", "derechos", "robots", "sitemap"]
        yield from (reverse(r) for r in fijas)
        yield from (reverse("clasificacion_periodo", args=[p]) for p in ("mes", "siempre", "nota"))
        for m in (Novela, Genero, Etiqueta, Persona, Grupo, Lista):
            yield m.objects.first().get_absolute_url()
        yield Novela.objects.filter(relaciones__isnull=False).first().get_absolute_url()
        yield reverse("perfil", args=["demo_olmo"])
        yield f"{n.get_absolute_url()}?grupo={Grupo.objects.first().slug}&p=2"
        yield "/explorar/?q=te&g=comedia&gx=horror&orden=nota&caps=5&nota=3.5&etiqueta=cocina&modo=o"
        yield "/explorar/?g=noexiste&nota=abc&caps=-3&orden=zzz&p=999"
        yield "/sugerencias/?q=lluvia"

    def test_anonimo(self):
        for r in self.rutas():
            with self.subTest(r):
                self.assertEqual(self.client.get(r).status_code, 200)
        for r in ("entrar", "registro", "password_reset", "password_reset_done", "password_reset_complete"):
            self.assertEqual(self.client.get(reverse(r)).status_code, 200, r)

    def test_con_cuenta(self):
        self.client.force_login(self.jefa)
        slug = Novela.objects.first().slug
        self.client.post(reverse("estante_guardar", args=[slug]), {"capitulo": "3", "nota": "4"})
        extra = [reverse(r) for r in ("mi_estante", "ajustes", "password_change", "lista_nueva",
                                      "proponer_novela", "proponer_grupo", "historial",
                                      "exportar", "notificaciones", "siguiendo", "filtros", "panel",
                                      "para_ti", "resumen", "importar", "importar_novelas", "plantilla_novelas")]
        extra += [reverse(r, args=[slug]) for r in ("resena_editar", "proponer_capitulo")]
        extra += [reverse("mi_estante") + "?estado=todo&orden=nota", "/?mias=1"]
        extra += [reverse(f"admin:{a}_changelist") for a in (
            "catalogo_novela", "catalogo_lanzamiento", "catalogo_grupo", "catalogo_aviso",
            "catalogo_resena", "cuentas_usuario", "anuncios_anuncio")]
        extra += [reverse("admin:catalogo_novela_add"), reverse("admin:anuncios_anuncio_add")]
        for r in [*self.rutas(), *extra]:
            with self.subTest(r):
                self.assertEqual(self.client.get(r).status_code, 200)

    def test_404(self):
        self.assertContains(self.client.get("/novela/nada/"), "No está en el almacén", status_code=404)

    def test_sitemap_usa_el_dominio_configurado(self):
        self.assertContains(self.client.get("/sitemap.xml"), "localhost:8000/novela/")


class Catalogo(Base):
    def test_contadores(self):
        self.n.refresh_from_db()
        self.assertEqual((self.n.num_lanzamientos, self.n.ultimo_capitulo), (3, 3))
        self.caps[2].delete()
        self.n.refresh_from_db()
        self.assertEqual((self.n.num_lanzamientos, self.n.ultimo_capitulo), (2, 2))

    def test_busqueda_sin_acentos_y_por_autor(self):
        self.n.autores.add(Persona.objects.create(nombre="Inés Núñez"))
        for q in ("corazon", "SAL corazón", "nunez"):
            self.assertContains(self.client.get("/explorar/", {"q": q}), "Corazón de sal")
        self.assertEqual(self.client.get("/sugerencias/?q=corazon").json()["novelas"][0]["titulo"], str(self.n))

    def test_generos_incluir_y_excluir(self):
        a, b = Genero.objects.get(slug="accion"), Genero.objects.get(slug="horror")
        self.n.generos.set([a, b])
        otra = Novela.objects.create(titulo="Otra", sinopsis="x")
        otra.generos.add(a)

        def titulos(**q):
            return {n.titulo for n in self.client.get("/explorar/", q).context["pagina"]}
        self.assertEqual(titulos(g=["accion"]), {"Corazón de sal", "Otra"})
        self.assertEqual(titulos(g=["accion", "horror"]), {"Corazón de sal"})
        self.assertEqual(titulos(g=["accion", "horror"], modo="o"), {"Corazón de sal", "Otra"})
        self.assertEqual(titulos(g=["accion"], gx=["horror"]), {"Otra"})

    def test_ir_cuenta_y_redirige(self):
        r = self.client.get(reverse("ir", args=[self.caps[0].pk]))
        self.assertRedirects(r, "https://example.com/1", fetch_redirect_response=False)
        self.caps[0].refresh_from_db()
        self.assertEqual(self.caps[0].clics, 1)

    def test_visitas_una_por_dia_y_sin_robots(self):
        url = self.n.get_absolute_url()
        for _ in range(3):
            self.client.get(url, headers={"user-agent": "Firefox"})
        self.client_class().get(url, headers={"user-agent": "Googlebot"})
        self.assertEqual(self.n.visitas.get().total, 1)

    def test_adulto(self):
        self.n.adulta = True
        self.n.save()
        url = self.n.get_absolute_url()
        self.assertNotContains(self.client.get("/"), "Corazón de sal")
        self.assertNotContains(self.client.get(url), "Una sinopsis.")
        self.client.post(url)
        self.assertContains(self.client.get(url), "Una sinopsis.")

    def test_capitulo_programado_no_se_ve(self):
        Lanzamiento.objects.create(novela=self.n, capitulo=99, url="https://example.com/99",
                                   fecha=timezone.now() + timedelta(days=1))
        self.assertNotContains(self.client.get("/"), "c99")
        self.assertNotContains(self.client.get(self.n.get_absolute_url()), "c99")


class Estante(Base):
    def test_guardar_novedades_y_seguir(self):
        self.client.force_login(self.ana)
        self.estante(estado="leyendo", capitulo="1", nota="4")
        e = Entrada.objects.get()
        self.assertEqual((e.capitulo, e.nota, e.nuevos), (1, 4, 2))
        self.n.refresh_from_db()
        self.assertEqual((self.n.lectores, self.n.nota_media), (1, 4))
        self.assertEqual(self.client.get("/").context["con_novedades"], 1)
        r = self.client.get(reverse("seguir_leyendo", args=[self.n.slug]))
        self.assertRedirects(r, reverse("ir", args=[self.caps[1].pk]), fetch_redirect_response=False)
        self.estante(quitar="1")
        self.n.refresh_from_db()
        self.assertEqual((self.n.lectores, self.n.notas), (0, 0))

    def test_actualizar_capitulo_conserva_estado_y_nota(self):
        self.client.force_login(self.ana)
        self.estante(estado="pausa", capitulo="1", nota="5")
        self.estante(capitulo="2")
        e = Entrada.objects.get()
        self.assertEqual((e.estado, e.nota, e.capitulo), ("pausa", 5, 2))

    def test_valores_raros(self):
        self.client.force_login(self.ana)
        for c in ("abc", "-4", "NaN", "Infinity", "9e99"):
            self.assertEqual(self.estante(capitulo=c).status_code, 302)
        self.assertFalse(Entrada.objects.exists())

    def test_no_redirige_fuera(self):
        self.client.force_login(self.ana)
        self.assertRedirects(self.estante(capitulo="1", volver="https://malo.example/"), self.n.get_absolute_url())

    def test_estante_privado(self):
        Entrada.objects.create(usuario=self.ana, novela=self.n)
        self.ana.estante_publico = False
        self.ana.save()
        self.assertNotContains(self.client.get(self.ana.get_absolute_url()), "Corazón de sal")

    def test_resena_sincroniza_nota(self):
        self.client.force_login(self.ana)
        url = reverse("resena_editar", args=[self.n.slug])
        self.client.post(url, {"nota": 2, "capitulo": 3, "texto": "No me convenció nada. " * 3})
        self.assertEqual(Entrada.objects.get().nota, 2)
        self.estante(nota="5")
        self.assertEqual(Resena.objects.get().nota, 5)

    def test_util_no_en_la_propia(self):
        r = Resena.objects.create(novela=self.n, usuario=self.ana, texto="x" * 50, nota=4)
        for u, esperado in ((self.ana, 0), (self.beto, 1), (self.beto, 0)):
            self.client.force_login(u)
            self.client.post(reverse("resena_util", args=[r.pk]))
            self.assertEqual(r.utiles.count(), esperado)

    def test_listas_solo_las_toca_su_dueno(self):
        l = Lista.objects.create(usuario=self.ana, titulo="Mía", publica=False)
        self.client.force_login(self.beto)
        self.assertEqual(self.client.get(l.get_absolute_url()).status_code, 404)
        self.assertEqual(self.client.get(reverse("lista_editar", args=[l.slug])).status_code, 404)
        self.client.post(reverse("lista_anadir", args=[self.n.slug]), {"lista": l.pk})
        self.assertEqual(l.items.count(), 0)
        self.client.force_login(self.ana)
        self.client.post(reverse("lista_anadir", args=[self.n.slug]), {"lista": l.pk})
        self.assertEqual(l.items.count(), 1)


class Envios(Base):
    def datos(self, **extra):
        return {"titulo": "Nueva", "nombres_autores": "Uno, Dos", "nombres_etiquetas": "Té, te, magia",
                "sinopsis": "Algo.", "tipo": "web", "origen": "zh", "estado": "curso",
                "generos": [Genero.objects.first().pk], **extra}

    def test_novela_espera_revision(self):
        self.client.force_login(self.ana)
        self.client.post(reverse("proponer_novela"), self.datos())
        n = Novela.objects.get(titulo="Nueva")
        self.assertEqual((n.revision, n.autores.count(), n.etiquetas.count()), ("pendiente", 2, 2))
        self.assertEqual(self.client.get(n.get_absolute_url()).status_code, 200)
        self.client.force_login(self.beto)
        self.assertEqual(self.client.get(n.get_absolute_url()).status_code, 404)
        self.assertEqual(self.client.post(reverse("estante_guardar", args=[n.slug])).status_code, 404)

    def test_capitulo_pendiente_y_publicar_desde_admin(self):
        self.client.force_login(self.ana)
        url = reverse("proponer_capitulo", args=[self.n.slug])
        d = {"grupo": self.grupo.pk, "capitulo": "4", "url": "https://example.com/4"}
        self.client.post(url, d)
        l = Lanzamiento.objects.get(capitulo=4)
        self.assertEqual(self.client.get(reverse("ir", args=[l.pk])).status_code, 404)
        self.assertContains(self.client.post(url, d), "ya está añadido")
        self.client.force_login(self.jefa)
        self.client.post(reverse("admin:catalogo_lanzamiento_changelist"),
                         {"action": "publicar", "_selected_action": [l.pk]})
        self.n.refresh_from_db()
        self.assertEqual(self.n.ultimo_capitulo, 4)

    def test_capitulos_en_bloque(self):
        url = reverse("proponer_capitulo", args=[self.n.slug])
        d = {"grupo": self.grupo.pk, "capitulo": "2", "hasta": "60", "url": "https://example.com/c-{n}"}
        self.client.force_login(self.ana)
        self.assertNotIn("hasta", self.client.get(url).context["form"].fields)
        self.client.force_login(self.jefa)
        self.assertContains(self.client.post(url, {**d, "url": "https://example.com/x"}), "Falta {n}")
        self.assertContains(self.client.post(url, {**d, "hasta": "9000"}), "como máximo")
        self.assertRedirects(self.client.post(url, d), self.n.get_absolute_url())
        self.n.refresh_from_db()
        self.assertEqual((self.n.num_lanzamientos, self.n.ultimo_capitulo), (60, 60))  # 2 y 3 ya estaban
        self.assertEqual(Lanzamiento.objects.get(capitulo=17).url, "https://example.com/c-17")
        self.assertEqual(len(self.client.get("/").context["pagina"]), 4)

    def test_portada_se_reduce(self):
        import tempfile
        from PIL import Image
        b = io.BytesIO()
        Image.new("RGB", (1600, 2400), "red").save(b, "JPEG")
        self.client.force_login(self.ana)
        with tempfile.TemporaryDirectory() as d, override_settings(MEDIA_ROOT=d):
            self.client.post(reverse("proponer_novela"), self.datos(
                portada=SimpleUploadedFile("IMG 1.jpg", b.getvalue(), "image/jpeg")))
            n = Novela.objects.get(titulo="Nueva")
            self.assertTrue(n.portada.name.endswith(".webp"))
            self.assertEqual((n.portada.width, n.portada.height), (600, 900))
            nombre = n.portada.name
            n.save()
            self.assertEqual(Novela.objects.get(pk=n.pk).portada.name, nombre)

    def test_enlace_peligroso(self):
        self.client.force_login(self.jefa)
        self.client.post(reverse("proponer_capitulo", args=[self.n.slug]),
                         {"capitulo": "5", "url": "javascript:alert(1)"})
        self.assertFalse(Lanzamiento.objects.filter(capitulo=5).exists())

    def test_confiable_publica_directo(self):
        self.ana.confiable = True
        self.ana.save()
        self.client.force_login(self.ana)
        self.client.post(reverse("proponer_novela"), self.datos())
        self.assertEqual(Novela.objects.get(titulo="Nueva").revision, "publicado")

    def test_aviso_trampa_y_limite(self):
        d = {"motivo": "otro", "mensaje": "hola"}
        self.client.post("/aviso/", {**d, "sitio": "spam"})
        self.assertEqual(Aviso.objects.count(), 0)
        for _ in range(35):
            self.client.post("/aviso/", d)
        self.assertEqual(Aviso.objects.count(), 30)


class Cuentas(Base):
    def test_registro_y_correo_repetido(self):
        d = {"username": "nuevo", "email": "ANA@example.com", "password1": "Zanahoria-77", "password2": "Zanahoria-77"}
        self.assertContains(self.client.post("/cuenta/registro/", d), "Ya hay una cuenta")
        self.assertRedirects(self.client.post("/cuenta/registro/", {**d, "email": "n@example.com"}), "/explorar/")

    def test_entrar_y_limite(self):
        ok = {"username": "ana", "password": "clave-larga-1"}
        self.assertRedirects(self.client.post("/cuenta/entrar/", ok), "/cuenta/estante/")
        self.client.logout()
        for _ in range(20):
            self.client.post("/cuenta/entrar/", {**ok, "password": "mal"})
        self.assertContains(self.client.post("/cuenta/entrar/", ok), "Demasiados intentos")

    def test_recuperar_ignora_host_falso(self):
        self.client.post("/cuenta/recuperar/", {"email": "ana@example.com"}, headers={"host": "malo.example"})
        self.assertIn("http://localhost:8000/cuenta/recuperar/", mail.outbox[0].body)

    def test_borrar_cuenta(self):
        Entrada.objects.create(usuario=self.ana, novela=self.n, nota=5)
        self.client.force_login(self.ana)
        self.client.post("/cuenta/borrar/", {"clave": "mal"})
        self.assertTrue(Usuario.objects.filter(username="ana").exists())
        self.client.post("/cuenta/borrar/", {"clave": "clave-larga-1"})
        self.assertFalse(Usuario.objects.filter(username="ana").exists())
        self.n.refresh_from_db()
        self.assertEqual((self.n.lectores, self.n.nota_media), (0, 0))


class Publicidad(Base):
    def setUp(self):
        super().setUp()
        self.ad = Anuncio.objects.create(nombre="x", espacio="cabecera", codigo="<b>COMPRA</b>")

    def test_se_muestra_salvo_donantes_y_adultos(self):
        self.assertContains(self.client.get("/"), "<b>COMPRA</b>")
        self.ana.sin_anuncios = True
        self.ana.save()
        self.client.force_login(self.ana)
        self.assertNotContains(self.client.get("/"), "COMPRA")
        self.client.logout()
        self.n.adulta = True
        self.n.save()
        self.client.post(self.n.get_absolute_url())
        self.assertNotContains(self.client.get(self.n.get_absolute_url()), "COMPRA")

    def test_caducado(self):
        self.ad.hasta = timezone.now() - timedelta(minutes=1)
        self.ad.save()
        self.assertNotContains(self.client.get("/"), "COMPRA")

    def test_ads_txt(self):
        self.assertEqual(self.client.get("/ads.txt").status_code, 404)
        with override_settings(ADS_TXT="google.com, pub-1, DIRECT, f0"):
            self.assertContains(self.client.get("/ads.txt"), "pub-1")

    def test_personal_sin_superusuario_no_toca_codigo(self):
        self.beto.is_staff = True
        self.beto.save()
        self.client.force_login(self.beto)
        self.assertEqual(self.client.get(reverse("admin:anuncios_anuncio_changelist")).status_code, 403)


class Personalizar(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.ana)

    def codigos(self):
        return [l.codigo for l in self.client.get("/").context["pagina"]]

    def test_filtros_de_novedades(self):
        g = Genero.objects.get(slug="horror")
        self.n.generos.add(g)
        Lanzamiento.objects.create(novela=self.n, capitulo=9, url="https://example.com/9")  # sin grupo
        self.assertEqual(len(self.codigos()), 4)
        self.client.post("/cuenta/filtros/", {"ocultar_grupos": [self.grupo.pk]})
        self.assertEqual(self.codigos(), ["c9"])
        self.client.post("/cuenta/filtros/", {"ocultar_generos": [g.pk]})
        self.assertEqual(self.codigos(), [])
        self.client.post("/cuenta/filtros/", {"ocultar_origenes": ["zh"]})
        self.assertEqual(self.codigos(), [])
        self.client.post("/cuenta/filtros/", {})
        self.assertEqual(len(self.codigos()), 4)
        self.client.post(reverse("ocultar_novela", args=[self.n.slug]))
        self.assertEqual(self.codigos(), [])
        self.assertContains(self.client.get("/explorar/"), "Corazón de sal")

    def test_ocultar_leidos_y_marcas(self):
        self.estante(capitulo="2")
        r = self.client.get("/")
        self.assertContains(r, "con-boton leido", 2)
        self.assertContains(r, "con-boton pendiente", 1)
        self.client.post("/cuenta/filtros/", {"ocultar_leidos": "on"})
        self.assertEqual(self.codigos(), ["c3"])

    def test_seguir_grupo_avisa_una_vez(self):
        vieja = Notificacion.objects.count()
        self.client.post(reverse("seguir_grupo", args=[self.grupo.slug]))
        self.caps[0].save()  # la novela ya la traducía antes de seguirlo
        self.assertEqual(Notificacion.objects.count(), vieja)
        otra = Novela.objects.create(titulo="Otra", sinopsis="x")
        for c in (1, 2):
            Lanzamiento.objects.create(novela=otra, grupo=self.grupo, capitulo=c, url="https://example.com/")
        self.assertIn("Linterna empezó a traducir", self.ana.notificaciones.get().texto)
        self.assertEqual(self.client.get("/").context["sin_leer"], 1)
        self.assertContains(self.client.get("/cuenta/avisos/"), 'class="nuevo"')
        self.assertEqual(self.client.get("/").context["sin_leer"], 0)

    def test_seguir_autor_y_adultas(self):
        p = Persona.objects.create(nombre="Bai")
        self.client.post(reverse("seguir_autor", args=[p.slug]))
        for adulta, total in ((True, 0), (False, 1)):
            n = Novela.objects.create(titulo=f"N {adulta}", sinopsis="x", adulta=adulta)
            n.autores.add(p)
            n.save()
            self.assertEqual(self.ana.notificaciones.count(), total)
        self.client.post(reverse("seguir_autor", args=[p.slug]))
        self.assertFalse(self.ana.seguimientos.exists())

    def test_avisa_del_envio(self):
        l = Lanzamiento.objects.create(novela=self.n, capitulo=8, url="https://example.com/",
                                       revision="pendiente", enviado_por=self.ana)
        self.assertFalse(self.ana.notificaciones.exists())
        l.revision = "rechazado"
        l.save()
        l.save()
        self.assertIn("no se ha aceptado", self.ana.notificaciones.get().texto)

    def test_lote_solo_lo_propio(self):
        self.estante(capitulo="1", nota="4")
        ajena = Entrada.objects.create(usuario=self.beto, novela=self.n)
        mia = self.ana.entradas.get()
        url = reverse("estante_lote")
        self.client.post(url, {"e": [mia.pk, ajena.pk, "x"], "accion": "terminada"})
        ajena.refresh_from_db(), mia.refresh_from_db()
        self.assertEqual((mia.estado, ajena.estado), ("terminada", "leyendo"))
        self.client.post(url, {"e": [mia.pk, ajena.pk], "accion": "quitar"})
        self.assertEqual(list(Entrada.objects.all()), [ajena])
        self.n.refresh_from_db()
        self.assertEqual((self.n.lectores, self.n.notas), (1, 0))

    def test_apuntes_privados_buscar_y_exportar(self):
        self.estante(capitulo="1")
        e = self.ana.entradas.get()
        url = reverse("apuntes", args=[e.pk])
        self.client.post(url, {"etiquetas": "té verde, favorita", "apuntes": "=secreto()"})
        t = "/cuenta/estante/?estado=todo&"
        for q, hay in (("q=corazon", 1), ("q=secreto", 1), ("etiqueta=favorita", 1), ("etiqueta=té", 0), ("genero=horror", 0)):
            self.assertEqual(len(self.client.get(t + q).context["pagina"]), hay, q)
        self.assertIn("'=secreto()", self.client.get("/cuenta/estante/exportar/").content.decode())
        self.client.force_login(self.beto)
        self.assertEqual(self.client.get(url).status_code, 404)
        for pagina in (self.ana.get_absolute_url(), self.n.get_absolute_url()):
            self.assertNotContains(self.client.get(pagina), "secreto")

    def test_historial(self):
        self.estante(capitulo="2")
        self.estante(capitulo="2")
        self.estante(capitulo="3")
        self.assertEqual([(h.desde, h.hasta) for h in Historial.objects.all()], [(2, 3), (0, 2)])


RSS = """<?xml version="1.0"?><rss version="2.0"><channel><title>Blog</title>
<item><title>Corazón de Sal – Vol. 2 Capítulo 15: El faro</title><link>https://g.example.com/15</link>
<pubDate>{hoy}</pubDate></item>
<item><title>Heart of Salt Chapter 14.5</title><link>https://g.example.com/14-5</link>
<pubDate>Mon, 06 Jan 2020 10:00:00 +0000</pubDate></item>
<item><title>Estamos de vacaciones</title><link>https://g.example.com/v</link></item>
<item><title>Corazón de sal 16</title><link>javascript:alert(1)</link></item></channel></rss>"""
ATOM = """<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Corazon de sal c20</title>
<link rel="edit" href="/x"/><link href="/20"/><updated>2024-01-02T03:04:05Z</updated></entry></feed>"""


class Feeds(Base):
    def setUp(self):
        super().setUp()
        self.n.otros_titulos = "Heart of Salt"
        self.n.save()
        self.grupo.feed = "https://g.example.com/feed/"
        self.grupo.save()

    def traer(self, xml):
        return feeds.traer(self.grupo, feeds.indice_titulos(), xml.encode())

    def test_rss(self):
        rss = RSS.replace("{hoy}", timezone.now().strftime("%a, %d %b %Y %H:%M:%S +0000"))
        self.assertEqual(self.traer(rss), (2, ["Estamos de vacaciones"]))
        a, b = Lanzamiento.objects.get(capitulo=15), Lanzamiento.objects.get(capitulo="14.5")
        self.assertEqual((a.volumen, a.revision, a.en_novedades, b.en_novedades), (2, "pendiente", True, False))
        a.revision = "rechazado"
        a.save()
        self.assertEqual(self.traer(rss)[0], 0)

    def test_atom_directo(self):
        self.grupo.feed_directo = True
        self.assertEqual(self.traer(ATOM), (1, []))
        l = Lanzamiento.objects.get(capitulo=20)
        self.assertEqual((l.url, l.revision), ("https://g.example.com/20", "publicado"))

    def test_reconocer(self):
        Novela.objects.create(titulo="Corazón", sinopsis="x")
        Novela.objects.create(titulo="Nivel 99", sinopsis="x")
        i = feeds.indice_titulos()
        for titulo, espera in (
            ("Corazón de sal Cap. 7", (self.n.pk, None, 7)), ("[Corazón de sal] v3c12", (self.n.pk, 3, 12)),
            ("Nivel 99 – Capítulo 4", (Novela.objects.get(titulo="Nivel 99").pk, None, 4)),
            ("Corazón de sal: reseña de 2 tomos y 3 extras", None), ("Corazón de sal", None),
            ("Descorazonado cap 3", None)):
            self.assertEqual(feeds.reconocer(titulo, i), espera, titulo)

    def test_no_entra_en_la_red_interna(self):
        for url in ("http://127.0.0.1/", "http://169.254.169.254/latest", "http://[::1]/", "file:///etc/passwd"):
            with self.assertRaises(ValueError):
                feeds.descargar(url)

    def test_feed_roto_no_para_a_los_demas(self):
        otro = Grupo.objects.create(nombre="Zeta", feed="https://z.example.com/")
        with mock.patch.object(feeds, "descargar", side_effect=[b"<roto", ATOM.encode()]):
            feeds.traer_todos()
        self.grupo.refresh_from_db()
        self.assertIn("No se pudo leer", self.grupo.feed_estado)
        self.assertEqual(otro.lanzamientos.count(), 1)


class Panel(Base):
    def test_solo_equipo(self):
        self.assertEqual(self.client.get("/panel/").status_code, 302)
        for u, codigo in ((self.ana, 403), (self.jefa, 200)):
            self.client.force_login(u)
            self.assertEqual(self.client.get("/panel/").status_code, codigo)
        self.client.force_login(self.ana)
        self.assertEqual(self.client.post("/panel/revisar/novela/", {"id": 1}).status_code, 403)

    def test_revisar(self):
        ls = [Lanzamiento.objects.create(novela=self.n, capitulo=c, url="https://example.com/",
                                         revision="pendiente", enviado_por=self.ana) for c in (8, 9)]
        a = Aviso.objects.create(motivo="otro", mensaje="hola <b>")
        self.client.force_login(self.jefa)
        self.assertContains(self.client.get("/panel/"), "hola &lt;b&gt;")
        self.client.post("/panel/revisar/capitulo/", {"id": [x.pk for x in ls], "accion": "publicado"})
        self.client.post("/panel/revisar/aviso/", {"id": a.pk})
        self.n.refresh_from_db(), a.refresh_from_db()
        self.assertEqual((self.n.ultimo_capitulo, a.resuelto, self.ana.notificaciones.count()), (9, True, 2))

    def test_busquedas_sin_resultado(self):
        nav = {"headers": {"user-agent": "Firefox"}}
        for q in ("Dragón azul", "dragon  AZUL", "corazon"):
            self.client.get("/explorar/", {"q": q}, **nav)
        self.client.get("/explorar/", {"q": "corazon de sal", "g": "horror"}, **nav)
        self.client_class().get("/explorar/", {"q": "dragón azul"}, **nav)
        b = BusquedaFallida.objects.get()
        self.assertEqual((b.texto, b.veces), ("dragon azul", 2))

    def test_datos_para_buscadores(self):
        self.n.sinopsis = "</script><script>alert(1)</script>"
        self.n.save()
        html = self.client.get(self.n.get_absolute_url()).content.decode()
        self.assertNotIn("<script>alert(1)", html)
        d = json.loads(html.split('ld+json">')[1].split("</script>")[0])
        self.assertEqual((d["name"], d["description"]), ("Corazón de sal", self.n.sinopsis))


class Importar(Base):
    def test_lista_pegada(self):
        self.n.otros_titulos = "Heart of Salt"
        self.n.save()
        Novela.objects.create(titulo="Nivel 99", sinopsis="x")
        self.client.force_login(self.ana)
        r = self.client.post("/cuenta/estante/importar/", {
            "texto": "heart of salt, 2\nNivel 99\nNo existe, la verdad - cap 7\n\n"},
            headers={"user-agent": "Firefox"})
        self.assertEqual((r.context["hechas"], r.context["perdidas"]), (2, ["No existe, la verdad"]))
        self.assertEqual({e.novela.titulo: e.capitulo for e in self.ana.entradas.all()},
                         {"Corazón de sal": 2, "Nivel 99": 0})
        self.assertEqual(BusquedaFallida.objects.get().texto, "no existe, la verdad")
        self.client.post("/cuenta/estante/importar/", {"texto": "Corazón de sal 1"})
        self.assertEqual(self.ana.entradas.get(novela=self.n).capitulo, 2)

    def test_ida_y_vuelta(self):
        Entrada.objects.create(usuario=self.ana, novela=self.n, capitulo="2.5", nota=4, estado="pausa",
                               etiquetas="té", apuntes="=ojo,\nseguir")
        self.client.force_login(self.ana)
        datos = self.client.get("/cuenta/estante/exportar/").content
        self.client.force_login(self.beto)
        self.client.post("/cuenta/estante/importar/", {"archivo": SimpleUploadedFile("a.csv", datos)})
        e = self.beto.entradas.get()
        self.assertEqual((float(e.capitulo), e.nota, e.estado, e.etiquetas, e.apuntes),
                         (2.5, 4, "pausa", "té", "=ojo,\nseguir"))

    def test_novelas(self):
        self.client.force_login(self.jefa)
        plantilla = self.client.get("/panel/importar/plantilla.csv").content.decode("utf-8-sig")
        filas = (plantilla + "Mala,,Uno,Texto,,,,,,,,Inventado,\n" + "Sin sinopsis,,Uno,,,,,,,,,Horror,\n"
                 + "Corazón de sal,,Uno,Texto,,,,,,,,Horror,\n")
        subir = lambda b: self.client.post("/panel/importar/", {"archivo": SimpleUploadedFile("n.csv", b)})
        r = subir(filas.encode())
        self.assertEqual((r.context["creadas"], [e[0] for e in r.context["errores"]]), (1, [3, 4, 5]))
        n = Novela.objects.get(titulo="Título de ejemplo")
        self.assertEqual((n.origen, n.tipo, n.anio, n.lista_otros_titulos, n.generos.count()),
                         ("zh", "web", 2021, ["Example Title", "Otro nombre"], 2))
        excel = "titulo;autores;sinopsis;generos\nÑandú;José;Corre.;Acción\n".encode("cp1252")
        self.assertEqual(subir(excel).context["creadas"], 1)
        self.client.force_login(self.ana)
        self.assertEqual(subir(excel).status_code, 403)

    def test_portada_gigante(self):
        from PIL import Image
        b = io.BytesIO()
        Image.new("1", (9000, 9000)).save(b, "PNG")
        self.client.force_login(self.ana)
        r = self.client.post(reverse("proponer_novela"), {
            "titulo": "G", "portada": SimpleUploadedFile("g.png", b.getvalue(), "image/png")})
        self.assertContains(r, "demasiados píxeles")


@override_settings(VERIFICAR_CORREO=True)
class Correo(Base):
    def test_confirmar(self):
        self.client.post("/cuenta/registro/", {
            "username": "nuevo", "email": "n@example.com", "password1": "Zanahoria-77", "password2": "Zanahoria-77"})
        enlace = next(l for l in mail.outbox[0].body.splitlines() if l.startswith("http"))
        ruta = enlace.replace("http://localhost:8000", "")
        self.assertRedirects(self.client.get("/listas/nueva/"), "/cuenta/ajustes/")
        self.assertEqual(self.estante(capitulo="1").status_code, 302)  # el estante sí funciona
        self.client.get(ruta[:-3] + "xx/")
        self.assertEqual(self.client.get("/listas/nueva/").status_code, 302)
        self.client.get(ruta)
        self.assertEqual(self.client.get("/listas/nueva/").status_code, 200)
        self.client.post("/cuenta/ajustes/", {"email": "otro@example.com"})
        self.assertEqual(len(mail.outbox), 2)
        self.client.get(ruta)  # el enlace del correo anterior ya no vale
        self.assertFalse(Usuario.objects.get(username="nuevo").correo_verificado)

    def test_correo_caido_no_impide_registrarse(self):
        with mock.patch("cuentas.correo.send_mail", side_effect=OSError), self.assertLogs("cuentas.correo"):
            self.client.post("/cuenta/registro/", {"username": "nuevo", "email": "n@example.com",
                                                   "password1": "Zanahoria-77", "password2": "Zanahoria-77"})
        self.assertTrue(Usuario.objects.filter(username="nuevo").exists())


@override_settings(CLAVE_PRIVADA="abre-te")
class Privado(Base):
    def test_solo_con_clave(self):
        r = self.client.get("/novela/corazon-de-sal/?grupo=x")
        self.assertRedirects(r, "/acceso/?a=%2Fnovela%2Fcorazon-de-sal%2F%3Fgrupo%3Dx")
        self.assertEqual(r["X-Robots-Tag"], "noindex, nofollow")
        self.assertRedirects(self.client.get("/trastienda/"), "/acceso/?a=%2Ftrastienda%2F")
        self.assertContains(self.client.get("/robots.txt"), "Disallow: /\n")
        self.assertEqual(self.client.get("/salud/").status_code, 200)
        self.assertNotContains(self.client.get("/acceso/"), "Corazón")
        self.assertContains(self.client.post("/acceso/", {"clave": "mala"}), "Esa no es la clave")
        self.assertRedirects(self.client.post("/acceso/?a=/generos/", {"clave": " abre-te "}), "/generos/")
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertRedirects(self.client.post("/acceso/?a=//malo.com", {"clave": "abre-te"}), "/")
        self.client.force_login(self.ana)  # iniciar sesión no pide la clave otra vez
        self.assertEqual(self.client.get("/").status_code, 200)
        with override_settings(CLAVE_PRIVADA="otra"):
            self.assertEqual(self.client.get("/").status_code, 302)

    def test_limite(self):
        for _ in range(15):
            self.client.post("/acceso/", {"clave": "mala"})
        self.assertContains(self.client.post("/acceso/", {"clave": "abre-te"}), "Demasiados")


class Entrar(Base):
    def entra(self, quien, clave="clave-larga-1"):
        self.client.logout()
        self.client.post("/cuenta/entrar/", {"username": quien, "password": clave})
        return self.client.session.get("_auth_user_id")

    def test_usuario_o_correo(self):
        for quien in ("ana", "Ana", "ana@example.com", "ANA@example.com"):
            self.assertEqual(self.entra(quien), str(self.ana.pk), quien)
        self.assertIsNone(self.entra("ana@example.com", "otra"))
        self.assertIsNone(self.entra("nadie@example.com"))
        Usuario.objects.filter(pk=self.ana.pk).update(is_active=False)
        self.assertIsNone(self.entra("ana@example.com"))

    def test_usuario_sin_arroba(self):
        r = self.client.post("/cuenta/registro/", {"username": "beto@example.com", "email": "z@example.com",
                                                   "password1": "Zanahoria-77", "password2": "Zanahoria-77"})
        self.assertContains(r, "no puede llevar @")


class Descubrir(Base):
    def test_para_ti(self):
        a, b = Genero.objects.all()[:2]
        self.n.generos.add(a)
        si = Novela.objects.create(titulo="Afín", sinopsis="x")
        si.generos.add(a)
        no = Novela.objects.create(titulo="Ajena", sinopsis="x")
        no.generos.add(b)
        adulta = Novela.objects.create(titulo="Adulta", sinopsis="x", adulta=True)
        adulta.generos.add(a)
        self.assertEqual(servicios.para_ti(self.ana), ([], []))
        e = Entrada.objects.create(usuario=self.ana, novela=self.n, nota=5)
        self.assertEqual(servicios.para_ti(self.ana), ([si], [a.nombre.lower()]))
        self.ana.ocultar_novelas.add(si)
        self.assertEqual(servicios.para_ti(self.ana)[0], [])
        e.nota = 1
        e.save()
        self.assertEqual(servicios.para_ti(self.ana), ([], []))

    def test_tambien_leen(self):
        otra = Novela.objects.create(titulo="Compañera", sinopsis="x")
        for i, u in enumerate((self.ana, self.beto, self.jefa)):
            self.assertEqual(list(servicios.tambien_leen(self.n, self.ana)), [])
            for n in (self.n, otra):
                Entrada.objects.create(usuario=u, novela=n)
        self.assertEqual(list(servicios.tambien_leen(self.n, self.ana)), [otra])
        self.assertContains(self.client.get(self.n.get_absolute_url()), "Quien la lee también lee")

    def test_resumen(self):
        self.client.force_login(self.ana)
        self.estante(capitulo="50")  # por donde iba al añadirla: no es lectura de hoy
        self.estante(capitulo="53")
        self.estante(capitulo="51")  # corregir hacia atrás no resta ni suma
        r = self.client.get("/cuenta/resumen/?anio=abc")
        self.assertEqual((r.context["total"], r.context["novelas"], r.context["dias"]), (3, 1, 1))


class Enlaces(Base):
    def test_se_confirma_antes_de_avisar(self):
        with mock.patch("catalogo.enlaces.existe", side_effect=lambda u: not u.endswith("/2")):
            self.assertEqual(enlaces.comprobar(), 3)
            self.assertEqual(enlaces.comprobar(), 0)  # recién mirados
            Lanzamiento.objects.update(comprobado=timezone.now() - timedelta(days=2))
            self.assertEqual(enlaces.comprobar(), 1)  # solo repite el dudoso
        self.client.force_login(self.jefa)
        r = self.client.get("/panel/")
        self.assertEqual([l.capitulo for l in r.context["caidos"]], [2])
        self.client.post("/panel/revisar/capitulo/", {"id": self.caps[1].pk, "accion": "retirar"})
        self.n.refresh_from_db()
        self.assertEqual(self.n.num_lanzamientos, 2)
        self.assertEqual(len(self.client.get("/panel/").context["caidos"]), 0)

    def test_por_web_y_dudas(self):
        with mock.patch("catalogo.enlaces.existe", return_value=True):
            self.assertEqual(enlaces.comprobar(por_web=2), 2)
        self.assertTrue(enlaces.existe("http://127.0.0.1/x"))  # no se mira la red interna
