# Monster Pusat Ghost Pro — Linux pil ve RGB uygulaması

Monster Pusat Ghost Pro (Compx tabanlı) kablosuz oyuncu faresi için Linux'ta pil durumunu
gösteren ve RGB ışıklarını kontrol eden bir uygulama. Windows sürücüsü gerekmez.

**Geliştirme ortamı:** Fedora tabanlı Linux · Monster Pusat Ghost Pro

- **Pil:** yüzde, şarj durumu, gerilim, sistem tepsisi simgesi
- **RGB ışık (şerit/logo):** kapalı, tek renk, gökkuşağı (hareketli/sabit/yanıp sönen), neon; renk, parlaklık, hız
- **DPI göstergesi:** kapalı / sabit / nefes efekti, parlaklık, hız
- **DPI kademe renkleri:** her kademe için ayrı renk
- **Genel:** hareket edince LED'leri kapatma, hareketsizlikte LED kapanma süresi
- **Yedek/geri yükleme:** flash belleğin tam yedeği

Desteklenen USB kimlikleri: `3554:f511` (kablolu fare) ve `3554:f512` (2.4G alıcı).

## Durum (dürüst özet)

- Protokol, üretici sürücüsünün (`Mouse Drive Beta`) .NET/yerel kodundan incelenerek çıkarıldı; adres haritası ve sağlama formülleri oradan doğrulandı.
- Birim testleri (`python3 -m unittest discover -s tests`) geçiyor; cihaz iletişimi sahte bir fare üzerinde test edildi.
- Alıcının (`3554:f512`) yapılandırma kanalı, cihaz taramasında doğrulandı.
- **Pil okuma ve RGB yazma gerçek fare üzerinde henüz test edilmedi.** Linux'ta `/dev/hidraw*` düğümleri yalnızca root'a açık; bu yüzden udev kuralını bir kez kurmanız gerekiyor. Kurulumdan sonra önce `battery` ve `backup` komutlarını deneyin, RGB yazmalarını ondan sonra kullanın.
- Bu proje Monster, Pusat veya Compx ile bağlantılı değildir ve resmi bir ürün değildir. Yazma işlemleri flash belleğe kalıcı olarak yazar; kendi sorumluluğunuzda kullanın ve ilk kullanımdan önce yedek alın.

## Gereksinimler

- Python 3.9+
- GUI için: PyGObject, GTK 3, (isteğe bağlı) libayatana-appindicator
  - Fedora/Nobara: `sudo dnf install python3-gobject gtk3 libayatana-appindicator-gtk3`

## Kurulum (bir kez)

Cihaza erişim için udev kuralı gerekir:

```bash
cd ~/ghostpro-linux
sudo ./scripts/install-udev-rule.sh
```

Kural, masaüstü oturumunuzdaki kullanıcıya yalnızca bu iki cihazın hidraw düğümleri için erişim verir (`TAG+="uaccess"`). Kaldırmak için: `sudo ./scripts/install-udev-rule.sh --kaldir`. Ardından fareyi (veya alıcıyı) yeniden takın.

## Kullanım

Komut satırı (proje klasöründen):

```bash
python3 -m ghostpro devices                      # bulunan cihazlar
python3 -m ghostpro battery                      # pil durumu
python3 -m ghostpro battery --watch 60           # her 60 sn'de bir
python3 -m ghostpro status                       # tüm ayarlar
python3 -m ghostpro rgb --mode single --color '#ff8800' --brightness 7 --speed 5
python3 -m ghostpro rgb --mode off
python3 -m ghostpro dpi-light --effect breathing --brightness 6 --speed 3
python3 -m ghostpro dpi-color --stage 2 --color '#00ff00'
python3 -m ghostpro idle-off --seconds 300       # LED'ler 5 dakika hareketsizlikten sonra kapanır
python3 -m ghostpro move-off on
python3 -m ghostpro backup                       # tam flash yedeği
python3 -m ghostpro restore DOSYA.bin --yes      # yedekten geri yükleme
python3 -m ghostpro gui                          # grafik arayüz
```

Grafik arayüz pencereyi kapatınca sistem tepsisinde çalışmaya devam eder. Tepsi menüsünden çıkabilirsiniz.

## Açılışta otomatik başlatma (isteğe bağlı)

Sisteme giriş yapınca GUI'nin açılması için bir masaüstü girdisi oluşturun. `/YOL/ILE/ghostpro-linux` kısmını proje klasörünün tam yolu ile değiştirin:

```bash
mkdir -p ~/.config/autostart
cat > ~/.config/autostart/ghostpro-gui.desktop << 'EOF'
[Desktop Entry]
Type=Application
Name=Pusat Ghost Pro
Exec=python3 -m ghostpro gui
Path=/YOL/ILE/ghostpro-linux
Icon=input-mouse
Terminal=false
EOF
```

## Güvenlik ve yedekler

- Her yazma işlemi, yazılan veriyi geri okuyarak doğrular.
- İlk yazmadan önce (günde bir kez) tüm flash belleğin yedeği `~/.local/share/ghostpro/backups/` altına alınır.
- Yazılan adresler yalnızca RGB, DPI göstergesi, DPI kademe renkleri, LED kapanma süresi ve hareket ayarıdır (aşağıdaki tabloya bakın).
- Yine de ilk kullanımdan önce `python3 -m ghostpro backup` ile manuel yedek almanızı öneririm.

## Protokol notları

Çerçeve: 17 bayt, rapor kimliği `0x08`, komut + adres + uzunluk + 10 bayt veri + sağlama
(tüm baytların toplamı `0x55`). Kullanılan komutlar: pil `0x04`, flash yazma `0x07`,
flash okuma `0x08`, sürüm `0x12`.

| Adres | Boyut | İçerik |
|---|---|---|
| 2 | 2 | aktif DPI kademe sayısı (değer + sağlama) |
| 12 + 4·i | 4 | DPI kademesi i: x, y, bayraklar, sağlama |
| 44 + 4·i | 4 | DPI kademesi i rengi: R, G, B, sağlama |
| 76 | 8 | DPI göstergesi: mod, parlaklık, hız, etkin (her biri + sağlama) |
| 160 | 9 | RGB şerit: mod, R, G, B, hız, parlaklık, sağlama, etkin, sağlama |
| 173 | 2 | hareketsizlikte LED kapanma süresi (10 sn birimi) |
| 179 | 2 | hareket edince LED kapatma |

Sağlama formülü: `(0x55 − değerlerin toplamı) mod 256`.

Referanslar: [MouseBattery](https://github.com/zhijuyingfeng/MouseBattery) (CompX/ATK pil protokolü),
[OpenMouse mouse-protocol](https://github.com/OpenMouse-Project/mouse-protocol) (CompX flash düzeni),
ve üretici sürücüsünün incelemesi.

## Testler

```bash
python3 -m unittest discover -s tests -v
```

## Lisans

MIT lisansı. Ayrıntılar için `LICENSE` dosyasına bakın. Yazılım "olduğu gibi" sunulur; flash belleğe yazma işlemlerinden doğabilecek sonuçlar için garanti verilmez.

## Proje yapısı

```
ghostpro/
  protocol.py   çerçeve, sağlama, pil/RGB/DPI kodlama-çözme
  hidraw.py     cihaz bulma (sysfs) ve hidraw iletişimi
  device.py     GhostPro: pil, flash okuma/yazma, RGB ve DPI işlemleri
  backup.py     günlük yedekler
  cli.py        komut satırı
  gui.py        GTK 3 arayüzü ve AyatanaAppIndicator tepsisi
udev/           70-ghostpro.rules
scripts/        install-udev-rule.sh
packaging/      masaüstü girdisi
tests/          birim ve sahte-cihaz testleri
```
