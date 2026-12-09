# Sınıf diyagramı (Adım 0)

Renkler kodda yok; sahiplik okuyarak ayrılır.

- **Adım 0, bu depoda:** `IOrder`, `IInventoryService`, `IShippingProvider`, `IStockObserver` ve bu diyagram.
- **Adım 1, Mehmet Ali:** `Product`, `FragileProduct`, `ColdChainProduct`, `Shelf`, `Warehouse`, `Order`, `ProductFactory`, `OrderBuilder`.
- **Adım 2, Nergis:** `InventoryManager` ve gözlemcinin tedarik davranışı.
- **Adım 3, Ziya:** `IOrderState` ailesi, `IPickingStrategy`, `FifoStrategy`, `NearestShelfStrategy`.
- **Adım 4, Dilara:** `FulfillmentFacade`, `IShippingStrategy`.

`IStockObserver` planda Nergis'in çıktısıdır. İmzasını Adım 0'a aldık; çünkü stok servisinin `attach` metodu bu tipi kullanır. Gövde Adım 2'de yazılır.

PlantUML kopyası: [class-diagram.puml](class-diagram.puml)

```mermaid
classDiagram
    direction TB

    class OrderStatus {
        <<enumeration>>
        PENDING
        PICKING
        PACKED
        SHIPPED
        CANCELLED
    }
    class HandlingProfile {
        <<enumeration>>
        STANDARD
        FRAGILE
        COLD_CHAIN
    }
    class OrderLine {
        <<value>>
        +sku
        +quantity
        +unit_weight_kg
        +unit_volume_m3
        +handling
    }
    class IOrder {
        <<interface>>
        +order_id
        +status
        +lines
        +destination
        +request_transition(target)
    }
    class IInventoryService {
        <<interface>>
        +available_quantity(sku)
        +reserve(order_id, lines)
        +release_reservation(id)
        +commit_reservation(id)
        +receive_stock(sku, qty)
        +find_stock(sku)
        +attach(observer)
    }
    class IStockObserver {
        <<interface>>
        +on_stock_critical(alert)
    }
    class IShippingProvider {
        <<interface>>
        +carrier_name
        +can_ship(order)
        +create_shipment(order)
    }

    class Product {
        <<abstract>>
        +sku
        +name
        +unit_weight_kg
        +unit_volume_m3
        +handling_profile()
    }
    class StandardProduct
    class FragileProduct
    class ColdChainProduct
    class Shelf {
        +shelf_id
        +aisle
        +bay
        +max_weight_kg
        +max_volume_m3
    }
    class Warehouse
    class Order
    class ProductFactory
    class OrderBuilder

    class InventoryManager
    class IOrderState {
        <<interface>>
        +handle(order, target)
    }
    class PendingState
    class PickingState
    class PackedState
    class ShippedState
    class CancelledState
    class IPickingStrategy {
        <<interface>>
        +arrange(placements)
    }
    class FifoStrategy
    class NearestShelfStrategy

    class FulfillmentFacade
    class IShippingStrategy {
        <<interface>>
        +select(order, providers)
    }

    Product <|-- StandardProduct
    Product <|-- FragileProduct
    Product <|-- ColdChainProduct
    Warehouse o-- Shelf
    ProductFactory --> Product
    OrderBuilder --> Order
    Order ..|> IOrder
    Order o-- OrderLine
    Order --> OrderStatus
    Order --> IOrderState
    OrderLine --> HandlingProfile
    Product --> HandlingProfile
    IOrderState <|.. PendingState
    IOrderState <|.. PickingState
    IOrderState <|.. PackedState
    IOrderState <|.. ShippedState
    IOrderState <|.. CancelledState
    PickingState --> IPickingStrategy
    IPickingStrategy <|.. FifoStrategy
    IPickingStrategy <|.. NearestShelfStrategy
    InventoryManager ..|> IInventoryService
    InventoryManager --> Warehouse
    InventoryManager --> IStockObserver
    FulfillmentFacade --> IOrder
    FulfillmentFacade --> IInventoryService
    FulfillmentFacade --> IShippingStrategy
    IShippingStrategy --> IShippingProvider
    IShippingProvider --> IOrder
```
