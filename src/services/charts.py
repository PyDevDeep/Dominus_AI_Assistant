import io

import matplotlib.pyplot as plt


def create_expenses_chart(categories_data: dict):
    # Налаштування стилю
    plt.style.use('dark_background')
    fig, ax = plt.subplots(figsize=(8, 6))
    
    categories = list(categories_data.keys())
    values = list(categories_data.values())
    
    # Використовуємо безпечний для лінтера спосіб і перетворюємо у звичайний список
    cmap = plt.get_cmap('Paired')
    colors = [cmap(i) for i in range(len(categories))]
    
    ax.pie(values, labels=categories, autopct='%1.1f%%', startangle=140, colors=colors)
    ax.set_title("Розподіл твоїх марнотратств")
    
    # Зберігаємо графік у буфер пам'яті
    buf = io.BytesIO()
    plt.savefig(buf, format='png')
    buf.seek(0)
    plt.close(fig)
    return buf